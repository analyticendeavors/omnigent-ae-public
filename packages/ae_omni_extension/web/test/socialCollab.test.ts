// The "Before you post" strip and the collaborator settings (2026-11-29): the rows a Short and a
// long video show, the disabled file button, the copy that runs inside the tap, and the hints.

import type { ExtensionContext } from "@omnigent/extension-sdk";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { SocialCollabSteps, SocialRules, SocialView } from "../src/api";
import { COLLAB_PAGE_HINT, COLLAB_WORDS_HINT, drawSettings, fillRules, rulesPatch } from "../src/socialSettings";
import { DRAFT_HAS_LINK, LINK_CANNOT_OPEN, LINK_COPIED, LINK_OPENED, NOT_ARCHIVED, collabStrip, ADD_CLOSING_HINT, CLOSING_LINE, COPY_DIAGRAM_HINT, withClosingLine } from "../src/socialCollab";
import { HINT_MAX } from "../src/hint";
import css from "../src/style.css?raw";

const sdk = vi.hoisted(() => ({ defineExtension: vi.fn() }));
vi.mock("@omnigent/extension-sdk", () => sdk);
const copied = vi.hoisted(() => ({ copyText: vi.fn(async (_text: string) => true) }));
vi.mock("../src/lot", () => copied);

const URL = "https://example-my.sharepoint.com/personal/x/Documents/short.mp4";
const steps = (fields: Partial<SocialCollabSteps> = {}): SocialCollabSteps => ({
  page: "Example Page",
  word: "widgets",
  video: { name: "short.mp4", url: URL },
  first_comment: { text: "Short: https://www.youtube.com/shorts/ccccccccccc\nFull video: https://youtu.be/bbbbbbbbbbb", full: true },
  draft_has_link: false,
  ...fields,
});

function ctx(open: (url: string) => Promise<void> = async () => undefined) {
  const openExternal = vi.fn(open);
  return { context: { navigation: { openExternal } } as unknown as ExtensionContext, openExternal };
}
const flush = () => new Promise((resolve) => setTimeout(resolve, 0));
const buttons = (strip: HTMLElement) => [...strip.querySelectorAll<HTMLButtonElement>("button")];

beforeEach(() => {
  copied.copyText.mockReset();
  copied.copyText.mockResolvedValue(true);
});

describe("the strip", () => {
  it("shows three rows for a Short, with the matched word as the muted label", () => {
    const strip = collabStrip(steps(), ctx().context, vi.fn()) as HTMLElement;
    expect(strip.querySelector(".cx-h b")?.textContent).toBe("Before you post");
    expect(strip.querySelector(".cx-h .meta")?.textContent).toBe("widgets post");
    const rows = [...strip.querySelectorAll("li")].map((li) => [".cx-k", ".cx-v", "button"].map((s) => li.querySelector(s)?.textContent));
    expect(rows).toEqual([
      ["Video", "short.mp4", "Get the file"],
      ["Collaborators", "Example Page", "Copy name"],
      ["First comment", "Short: https://www.youtube.com/shorts/ccccccccccc\nFull video: https://youtu.be/bbbbbbbbbbb", "Copy"],
    ]);
    // The two-link comment is never clamped; the one-line values keep the two-line clamp.
    expect([...strip.querySelectorAll(".cx-v")].map((n) => n.classList.contains("cx-all"))).toEqual([false, false, true]);
  });

  it("shows only the Collaborators row for a long video or a livestream, and nothing without steps", () => {
    const strip = collabStrip(steps({ video: null, first_comment: null }), ctx().context, vi.fn()) as HTMLElement;
    expect([...strip.querySelectorAll(".cx-k")].map((n) => n.textContent)).toEqual(["Collaborators"]);
    expect(collabStrip(undefined, ctx().context, vi.fn())).toBeNull();
  });

  it("shows the Video and First comment rows, and the link warning, for a Short with no match", () => {
    const strip = collabStrip(steps({ page: null, word: null, draft_has_link: true }), ctx().context, vi.fn()) as HTMLElement;
    expect([...strip.querySelectorAll(".cx-k")].map((n) => n.textContent)).toEqual(["Video", "First comment"]);
    expect(strip.querySelector(".cx-h .meta")).toBeNull();
    expect(strip.textContent).not.toContain("null");
    expect((strip.querySelector(".cx-link-warn") as HTMLElement).hidden).toBe(false);
    buttons(strip)[1].click();
    expect(copied.copyText).toHaveBeenLastCalledWith("Short: https://www.youtube.com/shorts/ccccccccccc\nFull video: https://youtu.be/bbbbbbbbbbb");
  });

  it("disables Get the file until the file is archived", () => {
    const strip = collabStrip(steps({ video: { name: null, url: null } }), ctx().context, vi.fn()) as HTMLElement;
    expect(strip.querySelector(".cx-v")?.textContent).toBe(NOT_ARCHIVED);
    expect(buttons(strip)[0].disabled).toBe(true);
  });

  it("copies the name and the comment inside the tap", () => {
    const say = vi.fn();
    const strip = collabStrip(steps(), ctx().context, say) as HTMLElement;
    buttons(strip)[1].click();
    expect(copied.copyText).toHaveBeenLastCalledWith("Example Page"); // called by the click itself, no await first
    buttons(strip)[2].click();
    expect(copied.copyText).toHaveBeenLastCalledWith("Short: https://www.youtube.com/shorts/ccccccccccc\nFull video: https://youtu.be/bbbbbbbbbbb");
  });

  it("opens the file with no copy, then offers the copy; a refusal says so and relabels; the next tap copies once", async () => {
    const say = vi.fn();
    const ok = ctx();
    const okStrip = collabStrip(steps(), ok.context, say) as HTMLElement;
    buttons(okStrip)[0].click();
    await flush();
    expect(ok.openExternal).toHaveBeenCalledWith(URL);
    expect(copied.copyText).not.toHaveBeenCalled();
    expect(say).toHaveBeenCalledTimes(1);
    expect(say).toHaveBeenCalledWith(LINK_OPENED, "info");
    const sent = buttons(okStrip)[0];
    expect(sent.textContent).toBe("Copy link");
    sent.click();
    expect(copied.copyText).toHaveBeenCalledWith(URL);
    await flush();
    expect(say).toHaveBeenLastCalledWith(LINK_COPIED, "info");
    expect(ok.openExternal).toHaveBeenCalledTimes(1);

    copied.copyText.mockClear();
    say.mockClear();
    const refused = ctx(async () => {
      throw new Error("refused");
    });
    const strip = collabStrip(steps(), refused.context, say) as HTMLElement;
    const get = buttons(strip)[0];
    expect(get.getAttribute("aria-label")).toBe("Get the LinkedIn video file");
    get.click();
    await flush();
    expect(copied.copyText).not.toHaveBeenCalled();
    expect(say).toHaveBeenCalledTimes(1);
    expect(say).toHaveBeenCalledWith(LINK_CANNOT_OPEN, "info");
    expect(get.textContent).toBe("Copy link");
    expect(get.getAttribute("aria-label")).toBe("Copy the video file link");

    say.mockClear();
    get.click();
    expect(copied.copyText).toHaveBeenCalledTimes(1);
    expect(copied.copyText).toHaveBeenCalledWith(URL);
    await flush();
    expect(say).toHaveBeenCalledWith(LINK_COPIED, "info");
    expect(get.textContent).toBe("Copy link");
    expect(refused.openExternal).toHaveBeenCalledTimes(1);
  });

  it("names the three buttons for what they act on, keeping the visible labels", () => {
    const strip = collabStrip(steps(), ctx().context, vi.fn()) as HTMLElement;
    expect(buttons(strip).map((b) => [b.textContent, b.getAttribute("aria-label")])).toEqual([
      ["Get the file", "Get the LinkedIn video file"],
      ["Copy name", "Copy the collaborator page name"],
      ["Copy", "Copy the first comment"],
    ]);
  });

  it("warns once when a Short's draft still has a link", () => {
    const strip = collabStrip(steps({ draft_has_link: true }), ctx().context, vi.fn()) as HTMLElement;
    expect(strip.querySelectorAll(".social-warn")).toHaveLength(1);
    expect(strip.querySelector(".social-warn")?.textContent).toBe(DRAFT_HAS_LINK);
    const long = collabStrip(steps({ video: null, first_comment: null, draft_has_link: true }), ctx().context, vi.fn()) as HTMLElement;
    expect(long.querySelector(".social-warn")).toBeNull();
  });
});

describe("the diagram rows", () => {
  const link = "https://analyticendeavors.com/diagram-tool?d=0123456789abcdef";
  const rows = (draft: string | null, add = vi.fn(async () => undefined)) => ({ url: link, draft, add });
  const keys = (strip: HTMLElement) => [...strip.querySelectorAll(".cx-k")].map((n) => n.textContent);

  it("stand alone without a collaborator match, with helper text on both buttons", () => {
    const strip = collabStrip(undefined, ctx().context, vi.fn(), rows("Text")) as HTMLElement;
    expect(keys(strip)).toEqual(["First comment", "Closing line"]);
    expect(strip.querySelector(".cx-h .meta")).toBeNull();
    expect([...strip.querySelectorAll(".cx-v")].map((n) => n.textContent)).toEqual([`Open this diagram and build your own: ${link}`, CLOSING_LINE]);
    expect(buttons(strip).map((b) => [b.textContent, b.title, b.type])).toEqual([
      ["Copy", COPY_DIAGRAM_HINT, "button"],
      ["Add to post", ADD_CLOSING_HINT, "button"],
    ]);
    expect(strip.querySelector("a")).toBeNull();
    buttons(strip)[0].click();
    expect(copied.copyText).toHaveBeenLastCalledWith(`Open this diagram and build your own: ${link}`);
  });

  it("follow the collaborator rows on a match", () => {
    const strip = collabStrip(steps({ video: null, first_comment: null }), ctx().context, vi.fn(), rows("Text")) as HTMLElement;
    expect(keys(strip)).toEqual(["Collaborators", "First comment", "Closing line"]);
  });

  it("appends after a blank line, once", () => {
    expect(withClosingLine("Text\n")).toBe(`Text\n\n${CLOSING_LINE}`);
    expect(withClosingLine(withClosingLine("Text"))).toBe(`Text\n\n${CLOSING_LINE}`);
    expect(withClosingLine("")).toBe(CLOSING_LINE);
  });
});

describe("the collaborator settings", () => {
  const rules: SocialRules = {
    video_li: true, video_community: true, short_li: true, short_li_days: 3, live_li: true,
    tool_every_days: 7, expert_per_week: 1, expert_weekday: 2, li_weekly_target: 3, gap_days: 7,
    alarm_hhmm: "09:00", tz: "UTC", collab_page: "", collab_words: [],
  };
  const draw = (r = rules) => {
    const host = document.createElement("div");
    document.body.appendChild(host);
    drawSettings(host, { rules: r, tools: [] } as unknown as SocialView, { context: ctx().context, changed: vi.fn(async () => undefined) });
    return host;
  };

  it("groups two rows under the heading, each with a hint of at most 140 characters", () => {
    const host = draw();
    const heading = [...host.querySelectorAll("h4")].find((h) => h.textContent === "Collaborator reminder");
    expect(heading).toBeDefined();
    for (const key of ["collab_page", "collab_words"]) {
      const input = host.querySelector(`[data-rule="${key}"]`) as HTMLElement;
      const tip = input.closest(".sv-set-row")?.querySelector<HTMLElement>(".ae-hint-btn");
      expect((tip?.dataset.hint ?? "").length).toBeGreaterThan(20);
      expect(tip?.dataset.hint?.length).toBeLessThanOrEqual(HINT_MAX);
      expect(tip?.tabIndex).not.toBe(-1);
    }
    expect(COLLAB_PAGE_HINT.length).toBeLessThanOrEqual(HINT_MAX);
    expect(COLLAB_WORDS_HINT.length).toBeLessThanOrEqual(HINT_MAX);
    expect((host.querySelector('[data-rule="collab_words"]') as HTMLInputElement).placeholder).toBe("word, another word, a phrase");
  });

  it("splits the comma list on save, sends only a change, and fills it back from the server's answer", () => {
    const host = draw();
    expect(rulesPatch(host, rules)).toBeNull();
    (host.querySelector('[data-rule="collab_page"]') as HTMLInputElement).value = " Example Page ";
    (host.querySelector('[data-rule="collab_words"]') as HTMLInputElement).value = "widgets, , data lake ,";
    expect(rulesPatch(host, rules)).toEqual({ collab_page: "Example Page", collab_words: ["widgets", "data lake"] });
    fillRules(host, { ...rules, collab_page: "Example Page", collab_words: ["widgets", "data lake"] });
    expect((host.querySelector('[data-rule="collab_words"]') as HTMLInputElement).value).toBe("widgets, data lake");
    (host.querySelector('[data-rule="collab_words"]') as HTMLInputElement).value = "";
    expect(rulesPatch(host, { ...rules, collab_page: "Example Page", collab_words: ["widgets"] })).toEqual({ collab_words: [] });
  });
});

describe("the stylesheet", () => {
  // jsdom only checks the `hidden` property; a class that sets `display` beats the browser's own
  // [hidden] rule, so every class this feature hides needs its own [hidden] rule (2026-11-29).
  it("has a [hidden] rule for each class the collaborator strip hides", () => {
    for (const cls of ["social-warn"]) {
      expect(css).toMatch(new RegExp(`\\.${cls}\\[hidden\\]\\s*\\{\\s*display:\\s*none`));
    }
  });

  it("lets a strip value use two lines and stretches the two collaborator inputs on a wide panel", () => {
    const value = css.slice(css.indexOf("\n.cx-v {"), css.indexOf("}", css.indexOf("\n.cx-v {")));
    expect(value).toContain("-webkit-line-clamp: 2");
    expect(value).toContain("overflow-wrap: break-word");
    expect(value).not.toContain("white-space: nowrap");
    expect(css).toContain("grid-template-columns: 7.5rem minmax(0, 1fr) auto;");
  });

  it("makes the strip a container and stacks each row when it is narrow", () => {
    expect(css).toContain("container: cxstrip / inline-size;");
    const at = css.indexOf("@container cxstrip (max-width: 419px)");
    expect(at).toBeGreaterThan(-1);
    const block = css.slice(at, css.indexOf("\n}\n", at));
    expect(block).toContain("grid-template-columns: minmax(0, 1fr) auto;");
    expect(block).toContain('"k b"');
    expect(block).toContain('"v v"');
  });
});
