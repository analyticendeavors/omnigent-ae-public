// The three-pane full view's pure helpers: the list's day groups, the facts line and the files list.
import { describe, expect, it } from "vitest";
import type { SocialSlot, SocialSlotDetail } from "../src/api";
import { longWhen, pictureDetail, postFiles, rowMeta, weekGroups } from "../src/socialPanes";

const HOUR = 3_600_000;
const NOW = Date.parse("2026-11-11T20:00:00Z"); // Wed Nov 11, 12:00 PM in Los Angeles
const TZ = "America/Los_Angeles";
const at = (hours: number) => new Date(NOW + hours * HOUR).toISOString();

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
  url: null,
  has_draft: true,
  draft_preview: "Preview",
  topic: null,
  draft_by: "auto",
  posted: null,
  ...fields,
});

const detail = (fields: Partial<SocialSlotDetail> = {}): SocialSlotDetail => ({ ...slot("d", 0), draft: null, ...fields });

describe("the list's day groups", () => {
  const slots = [
    slot("late-tue", -26),
    slot("late-wed", -2),
    slot("later-wed", 3),
    slot("posted-wed", -4, { state: "posted" }),
    slot("skip-thu", 24, { state: "skipped" }),
    slot("skip-thu-2", 25, { state: "skipped" }),
    slot("yt-fri", 48, { platform: "yt_community", kind: "video" }),
    slot("next-week", 24 * 8),
  ];

  it("gives all seven days, Monday first, with empty days, the skipped folded and the late counted", () => {
    const groups = weekGroups(slots, TZ, "all", "2026-11-11", NOW);
    expect(groups.map((g) => g.day)).toEqual(["2026-11-09", "2026-11-10", "2026-11-11", "2026-11-12", "2026-11-13", "2026-11-14", "2026-11-15"]);
    const [mon, tue, wed, thu, fri] = groups;
    expect(mon.live).toEqual([]);
    expect(tue.live.map((s) => s.id)).toEqual(["late-tue"]);
    expect(tue.late).toBe(1);
    expect(wed.today).toBe(true);
    expect(wed.live.map((s) => s.id)).toEqual(["posted-wed", "late-wed", "later-wed"]);
    expect(wed.late).toBe(1); // a posted post is never late
    expect(thu.live).toEqual([]);
    expect(thu.skipped.map((s) => s.id)).toEqual(["skip-thu", "skip-thu-2"]);
    expect(fri.live.map((s) => s.id)).toEqual(["yt-fri"]);
    expect(groups.flatMap((g) => g.live).map((s) => s.id)).not.toContain("next-week");
  });

  it("follows the filter", () => {
    const groups = weekGroups(slots, TZ, "youtube", "2026-11-11", NOW);
    expect(groups.flatMap((g) => g.live).map((s) => s.id)).toEqual(["yt-fri"]);
  });

  it("lists only the days with late posts, from any week, when late only", () => {
    const old = slot("old", -24 * 20);
    const groups = weekGroups([...slots, old], TZ, "all", "2026-11-11", NOW, true);
    expect(groups.map((g) => [g.day, g.live.map((s) => s.id), g.late])).toEqual([
      ["2026-10-22", ["old"], 1],
      ["2026-11-10", ["late-tue"], 1],
      ["2026-11-11", ["late-wed"], 1],
    ]);
  });

  it("reads each row's meta line: time or late, kind, page", () => {
    expect(rowMeta(slot("a", -2), NOW, TZ)).toBe("late · Expert");
    expect(rowMeta(slot("b", 3, { kind: "short", channel: "hc" }), NOW, TZ)).toBe("3:00 PM · Short · HC");
    expect(rowMeta(slot("c", -2, { state: "posted", kind: "tool" }), NOW, TZ)).toBe("Posted · Tool");
  });
});

describe("a due time", () => {
  it("is its day and time on the rules' clock", () => {
    expect(longWhen(Date.parse("2026-12-01T14:00:00Z"), TZ)).toBe("Tue Dec 1, 6:00 AM");
  });
});

describe("the files list", () => {
  it("lists the picture and a Short's archived LinkedIn MP4, with its SharePoint link", () => {
    const files = postFiles(
      detail({
        kind: "short",
        visual: { kind: "thumbnail" },
        collab_steps: { page: null, word: null, video: { name: "short-q.mp4", url: "https://example.sharepoint.com/x" }, first_comment: null, draft_has_link: false },
      }),
    );
    expect(files).toEqual([
      { kind: "picture", name: "Thumbnail", detail: "Picture" },
      { kind: "video", name: "Short for LinkedIn", detail: "short-q.mp4 · SharePoint", url: "https://example.sharepoint.com/x" },
    ]);
  });

  it("adds the full episode's file once its SharePoint link is in (2026-12-04)", () => {
    const steps = { page: null, word: null, video: { name: "short-q.mp4", url: "https://example.sharepoint.com/s" }, first_comment: null, draft_has_link: false };
    const files = postFiles(detail({ kind: "short", collab_steps: { ...steps, full_file: { name: "episode-12.mp4", url: "https://example.sharepoint.com/f" } } }));
    expect(files.map((f) => f.name)).toEqual(["Short for LinkedIn", "Full episode"]);
    expect(files[1]).toEqual({ kind: "video", name: "Full episode", detail: "episode-12.mp4 · SharePoint", url: "https://example.sharepoint.com/f", full: true });
    expect(postFiles(detail({ kind: "short", collab_steps: { ...steps, full_file: { name: null, url: "https://example.sharepoint.com/f" } } }))[1].detail).toBe("Full episode file · SharePoint");
    expect(postFiles(detail({ kind: "short", collab_steps: steps })).map((f) => f.name)).toEqual(["Short for LinkedIn"]);
  });

  it("leaves the video out until it is archived, and has nothing without a picture", () => {
    const pending = { page: null, word: null, video: { name: null, url: null }, first_comment: null, draft_has_link: false };
    expect(postFiles(detail({ visual: { kind: "tool" }, collab_steps: pending })).map((f) => f.name)).toEqual(["Tool image"]);
    expect(postFiles(detail())).toEqual([]);
  });

  const SHORT = { id: "short" as const, name: "Short thumbnail", key: "aaaaaaaaaaa" };
  const VIDEO = { id: "video" as const, name: "Video thumbnail", key: "bbbbbbbbbbb" };
  const names = (fields: object, gone?: (thumb: { id: string }) => boolean) => postFiles(detail({ kind: "short", thumbnails: [SHORT, VIDEO], ...fields }), gone).map((f) => f.name);

  it("has the Short's and the video's thumbnail in place of the thumbnail the post shares (2026-12-29)", () => {
    const visual = { kind: "thumbnail" as const, key: SHORT.key };
    expect(names({ visual })).toEqual(["Short thumbnail", "Video thumbnail"]);
    expect(names({ visual, thumbnails: [SHORT] })).toEqual(["Short thumbnail"]);
    expect(names({ kind: "live", visual: { kind: "thumbnail", key: "ccccccccccc" }, thumbnails: [{ id: "video", name: "Livestream thumbnail", key: "ccccccccccc" }] })).toEqual(["Livestream thumbnail"]);
    // Picked again over an upload, it is still that thumbnail.
    expect(names({ visual: { kind: "made", key: `c0:${SHORT.key}` }, visual_choice: "c0", visuals: [{ id: "c0", kind: "picture", label: "The video's own picture", key: SHORT.key }] })).toEqual(["Short thumbnail", "Video thumbnail"]);
    expect(names({ visual, thumbnails: undefined })).toEqual(["Thumbnail"]); // an older server
  });

  it("keeps another picture of the post, with the thumbnails after it, and the files last", () => {
    const made = { visual: { kind: "made", key: "c1:aa" }, visual_choice: "c1", visuals: [{ id: "c1", kind: "picture", label: "Your picture", key: "aa" }] };
    const video = { name: "s.mp4", url: "https://example.sharepoint.com/s" };
    expect(names({ ...made, collab_steps: { page: null, word: null, video, first_comment: null, draft_has_link: false } })).toEqual(["Your picture", "Short thumbnail", "Video thumbnail", "Short for LinkedIn"]);
    expect(names({ visual: undefined })).toEqual(["Short thumbnail", "Video thumbnail"]);
  });

  it("leaves out a thumbnail that turned out to be gone, and brings back the plain row only when none is left", () => {
    const visual = { kind: "thumbnail" as const, key: SHORT.key };
    expect(names({ visual }, (thumb) => thumb.id === "video")).toEqual(["Short thumbnail"]);
    // Both gone: the post's own picture is offered again.
    expect(names({ visual }, () => true)).toEqual(["Thumbnail"]);
    expect(names({ visual, thumbnails: [SHORT] }, () => true)).toEqual(["Thumbnail"]);
  });

  it("names a picture's type and pixel size", () => {
    expect(pictureDetail("image/jpeg", 1280, 720)).toBe("JPG · 1,280 × 720");
    expect(pictureDetail("image/png", 0, 0)).toBe("PNG");
  });
});
