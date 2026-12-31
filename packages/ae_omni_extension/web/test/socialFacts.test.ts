// @vitest-environment jsdom
// "Facts and sources" and the check on the open post (2026-12-22). Invented posts and pages only.
import type { ExtensionContext } from "@omnigent/extension-sdk";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const sdk = vi.hoisted(() => ({ defineExtension: vi.fn() }));
vi.mock("@omnigent/extension-sdk", () => sdk);
const copied = vi.hoisted(() => ({ copyText: vi.fn(async (..._args: string[]) => true) }));
vi.mock("../src/lot", async (original) => ({ ...(await original<object>()), copyText: copied.copyText }));

import type { SocialView } from "../src/api";
import css from "../src/style.css?raw";
import { newHashtags, resetFolds, sourceLink, withHashtags } from "../src/social/facts";
import { resetPictureKind } from "../src/social/pictureKind";
import { closePost, openPost } from "../src/social/post";
import { AUTOSAVE_MS, resetSavers } from "../src/social/postSave";
import { firstComment, relinkComment } from "../src/social/postSteps";
import { DRAFT_POLL_MS } from "../src/social/postText";

const NOW = Date.parse("2026-12-22T20:00:00Z");
const PAGE = "https://learn.microsoft.com/kettles/themes";
const SOURCES = [{ title: "Kettle themes", url: PAGE }, { title: "Pots", url: "https://docs.databricks.com/pots" }];
const post = (over: object = {}): any => ({
  id: "p1", kind: "own", platform: "linkedin", channel: "ae", anchor: null, due: new Date(NOW + 86_400_000).toISOString(), skippable: false, state: "planned", rescheduled: false, orphan: false,
  draft_error: null, title: null, tool: null, url: null, topic: "Kettles", posted: null, has_draft: true, draft: { text: "Kettles hold water.", topic: null, by: "reid", edited: true },
  sources: [], facts: [], first_comment_text: "", check: null, ...over,
});
let slot: any;
let host: HTMLElement;
let refuse: Record<string, number>;
let live = true;
const request = vi.fn();
const openExternal = vi.fn(async (_url: string) => undefined);
const CHECK = "/v1/ae/social/check";
const flush = async () => { for (let i = 0; i < 8; i++) await vi.advanceTimersByTimeAsync(0); };
const q = <T extends HTMLElement = HTMLElement>(sel: string) => host.querySelector<T>(sel) as T;
const button = () => q<HTMLButtonElement>('[data-k="check-post"]');
const words = () => q(".st-fact-say")?.textContent ?? "";
const paths = () => request.mock.calls.map(([c]) => c.path as string);
const box = () => q<HTMLTextAreaElement>(".sv-ed-text");
const type = (text: string) => { box().value = text; box().dispatchEvent(new Event("input")); };
const k = (key: string) => q<HTMLButtonElement>(`[data-k="${key}"]`);
/** Open the post and unfold every fact: the ones to check stand first. */
const openAll = async (over: object = {}) => {
  await open(over);
  for (const key of ["facts", "facts-all"]) if (k(key)?.getAttribute("aria-expanded") === "false") k(key).click();
};
const open = async (over: object = {}) => {
  slot = post(over);
  openPost(host, "p1", {
    context: { server: { request }, navigation: { openExternal, share: vi.fn(async () => ({ available: false })) } } as unknown as ExtensionContext,
    view: () => ({ rules: { tz: "America/Los_Angeles" }, slots: [], channel_ids: {}, ...(live ? { drafter_live: true } : {}) }) as unknown as SocialView,
    changed: async () => undefined, closed: vi.fn(), deleted: vi.fn(),
  });
  await flush();
};

beforeEach(() => {
  vi.useFakeTimers({ now: NOW, toFake: ["Date", "setTimeout", "clearTimeout"] });
  vi.clearAllMocks();
  resetSavers();
  resetPictureKind();
  resetFolds();
  refuse = {};
  live = true;
  window.matchMedia = (() => ({ matches: false, addEventListener: () => undefined, removeEventListener: () => undefined })) as never;
  request.mockImplementation(async ({ path, body }: any) => {
    if (refuse[path]) return { ok: false, status: refuse[path], body: { error: { code: "x", message: "not now" } } };
    if (path === "/v1/ae/social/draft") slot = { ...slot, draft: { text: body.text, topic: null, by: "reid", edited: true } };
    if (path === CHECK) slot = { ...slot, check: { state: "queued", error: null, at: null, stale: false, hashtags: [] } };
    return { ok: true, status: 200, body: structuredClone(slot) };
  });
  host = document.createElement("div");
  document.body.replaceChildren(host);
});
afterEach(() => {
  closePost(host);
  vi.useRealTimers();
});

describe("facts and sources", () => {
  it("shows each fact with its page, and a warning for one with none", async () => {
    await openAll({ sources: SOURCES, facts: [{ text: "Kettles hold water", source: 0 }, { text: "Pots sing", source: null }], check: { state: "done", at: "2026-12-22T19:00:00Z", stale: false, hashtags: [] } });
    const rows = [...host.querySelectorAll(".st-fact")];
    expect(rows[1].className).toContain("is-ok");
    expect(rows[1].textContent).toContain("Kettle themes, Microsoft Learn");
    expect(rows[0].className).toContain("is-warn");
    expect(rows[0].textContent).toContain("No page found that says this. Check it, or cut it.");
    expect(rows[2].textContent).toContain("Also read: Pots, Databricks docs");
    const a = q<HTMLAnchorElement>(".st-fact a");
    expect([a.target, a.rel, a.href]).toEqual(["_blank", "noopener noreferrer", PAGE]);
    a.click();
    expect(openExternal).toHaveBeenCalledWith(PAGE);
    expect(words()).toBe("Checked Dec 22, 11:00 AM.");
  });

  it("names the owner's own pages, and links only the addresses the server takes", () => {
    const repo = "https://github.com/example-owner/example-mod";
    const site = "https://tools.example.com";
    const own = ["github.com/example-owner/example-mod", "tools.example.com"];
    const of = (url: string) => sourceLink({ title: "t", url }, own);
    for (const url of [repo, `${repo}#readme`, `${repo}/blob/main/docs/check.md#a`]) expect(of(url)?.site, url).toBe("Your repo");
    for (const url of [site, `${site}/`, `${site}/tools/example/`]) expect(of(url)?.site, url).toBe("Your website");
    // leak-scan: allow=email reason="a link with user info that must be refused, no address"
    const bad = ["https://github.com/example-owner/other", `${repo}-fork`, `${repo}/`, `${repo}/issues/1`, `${repo}/discussions/1`, `${repo}/blob/main`, `${repo}/blob/main/a/`, `${repo}/blob/dev/a.md`, `${repo}/blob/main/../..`, `${repo}/blob/main/%2e%2e/a`, `${repo}?a=1`, `${repo}?`, "https://GitHub.com/example-owner/example-mod", ` ${repo}`, `${site}/a/../b`, `${site}//a`, `${site}/a?x`, `${site}/a%20b`, `${site}:443/a`, "https://user@tools.example.com/a", "https://www.tools.example.com/a", "https://tools.example.com.example.org/a"];
    for (const url of bad) expect(of(url), url).toBeNull();
    // The server's limit: 500 code points, so a sign of two UTF-16 units counts once.
    const long = (n: number, end = "") => `${site}/${"a".repeat(n - site.length - 1 - [...end].length)}${end}`;
    for (const end of ["", "#\u{1F600}"]) {
      expect(of(long(500, end))?.site, end).toBe("Your website");
      expect(of(long(501, end)), end).toBeNull();
    }
    // An older server names no places; an entry is compared as text, never as a pattern.
    expect(sourceLink({ title: "t", url: repo })).toBeNull();
    expect(sourceLink({ title: "t", url: site }, [])).toBeNull();
    expect(sourceLink({ title: "t", url: "https://toolsxexample.com" }, own)).toBeNull();
    expect(sourceLink({ title: "t", url: "https://github.com/a" }, ["github.com"])).toBeNull();
    expect(sourceLink({ title: "t", url: PAGE }, own)?.site).toBe("Microsoft Learn");
  });

  it("says which of the owner's pages disagrees, and counts a mix without saying docs", async () => {
    const own_sources = ["github.com/example-owner/example-mod", "tools.example.com"];
    const repo = { title: "Readme", url: "https://github.com/example-owner/example-mod" };
    const site = { title: "Tool", url: "https://tools.example.com/tools/" };
    await open({ own_sources, sources: [repo, site, SOURCES[0]], facts: [{ text: "a", source: 0, against: "Not a." }, { text: "b", source: 1, against: "Not b." }, { text: "c", source: 2, against: "Not c." }] });
    const rows = [...host.querySelectorAll(".st-fact.is-err")];
    expect(rows.map((r) => r.querySelector(".sr-only")!.textContent)).toEqual(["Your repo disagrees: ", "Your website disagrees: ", "Docs disagree: "]);
    expect(rows.map((r) => r.querySelector("small")!.textContent)).toEqual(['Your repo says: "Not a."Readme, Your repo', 'Your website says: "Not b."Tool, Your website', 'The docs say: "Not c."Kettle themes, Microsoft Learn']);
    expect(q(".st-facts-n .is-err").textContent).toBe("3 disagree");
    closePost(host);
    resetFolds();
    await open({ own_sources, sources: [repo], facts: [{ text: "a", source: 0, against: "Not a." }] });
    expect(q(".st-facts-n .is-err").textContent).toBe("1 disagrees");
  });

  it("links only a plain https page of the two sites", () => {
    // leak-scan: allow=email reason="links with user info that must be refused, no address"
    const bad = ["javascript:alert(1)", "http://learn.microsoft.com/a", "https://learn.microsoft.com.example.com/a", "https://user:pw@learn.microsoft.com/a", "https://user@docs.databricks.com/a", "https://learn.microsoft.com:8443/a", "https://example.com/learn.microsoft.com", "data:text/html,x", "//learn.microsoft.com/a", "constructor", ""];
    for (const url of bad) expect(sourceLink({ title: "t", url }), url).toBeNull();
    expect(sourceLink(undefined)).toBeNull();
    expect(sourceLink({ title: "t", url: PAGE })?.site).toBe("Microsoft Learn");
  });

  it("links no page of Microsoft Learn that its visitors write", () => {
    const at = (path: string) => sourceLink({ title: "t", url: `https://learn.microsoft.com${path}` });
    const theirs = ["/en-us/answers/questions/1/x", "/answers/a/2", "/en-us/ANSWERS", "/en-us/%61nswers/questions/1", "/en-us/%2561nswers/questions/1", "/en-us%2Fanswers/questions/1", "/x/y//answers?z=1", "/users/someone", "/en-us/users/someone/collections/1", "//en-us//users/someone", "/sr-latn-rs/collections/abc", "/en-us/plans/abc", "/en-us/archive/msdn-technet-forums/1", "/en-us/fabric/../users/someone", "/en-us/fabric/%2E%2e/users/someone", "/en-us/%zz"];
    for (const path of theirs) expect(at(path), path).toBeNull();
    for (const path of ["", "/en-us/graph/api/resources/users", "/en-us/dotnet/standard/collections/", "/en-us/azure/ai/question-answers-overview?q=answers"]) expect(at(path), path).not.toBeNull();
    expect(sourceLink({ title: "t", url: "https://docs.databricks.com/users/a" })).not.toBeNull();
  });

  it("puts hostile words in as words, and shows a hostile link as no page at all", async () => {
    const evil = '<img src=x onerror="alert(1)">';
    await openAll({ sources: [{ title: evil, url: PAGE }, { title: "Click me", url: "javascript:alert(1)" }], facts: [{ text: evil, source: 0 }, { text: "b", source: 1 }, { text: "c", source: 9 }], check: { state: "failed", error: evil, at: null, stale: false, hashtags: ["#ok1", "<b>", "#bad tag"] } });
    expect(q(".st-post-side").querySelector("img")).toBeNull();
    expect(q(".st-fact.is-ok").textContent).toContain(evil);
    expect(host.querySelectorAll(".st-fact a")).toHaveLength(1);
    expect(host.querySelectorAll(".st-fact.is-warn")).toHaveLength(2);
    expect(host.textContent).not.toContain("Click me");
    expect(words()).toContain(evil);
    expect(newHashtags({ state: "done", hashtags: ["#ok1", "<b>", "#bad tag", "#OK1"] }, "")).toEqual(["#ok1"]);
  });

  it("says when the docs disagree, with the page's sentence and its link", async () => {
    const against = "Kettles never hold water.";
    await openAll({ sources: SOURCES, facts: [{ text: "Kettles hold water", source: 0, against }, { text: "Pots sing", source: null, against: null }, { text: "Pots shine", source: 1, against: null }] });
    const rows = [...host.querySelectorAll(".st-fact")];
    expect(rows.map((r) => r.className)).toEqual(["st-fact is-err", "st-fact is-warn", "st-fact is-ok"]); // and no "Also read"
    expect(rows[0].querySelector("svg")).not.toBeNull();
    expect(rows[0].querySelector(".sr-only")!.textContent).toBe("Docs disagree: ");
    expect(rows[0].textContent).toContain("Kettles hold water");
    const under = rows[0].querySelector("small")!;
    expect(under.textContent).toBe(`The docs say: "${against}"Kettle themes, Microsoft Learn`);
    expect(under.querySelector("br")).not.toBeNull();
    under.querySelector("a")!.click();
    expect(openExternal).toHaveBeenCalledWith(PAGE);
  });

  it("shows a hostile sentence as words only", async () => {
    const against = '<img src=x onerror="alert(1)"> <a href="https://example.com/x">https://example.com/x</a>';
    await open({ sources: SOURCES, facts: [{ text: "a", source: 0, against }] });
    const fact = q(".st-fact.is-err");
    expect(fact.textContent).toContain(`The docs say: "${against}"`);
    expect(fact.querySelector("img")).toBeNull();
    expect([...fact.querySelectorAll("a")].map((a) => a.href)).toEqual([PAGE]);
  });

  it("treats a disagreeing page whose link is refused as not found", async () => {
    await open({ sources: [{ title: "Click me", url: "https://example.com/x" }, SOURCES[1]], facts: [{ text: "a", source: 0, against: "Not a." }, { text: "b", source: 7, against: "Not b." }, { text: "c", source: 1, against: "No c." }] });
    const rows = [...host.querySelectorAll(".st-fact")];
    expect(rows.map((r) => r.className)).toEqual(["st-fact is-warn", "st-fact is-warn", "st-fact is-err"]);
    expect(rows[0].textContent).toContain("Not found: ");
    expect(q(".st-facts").textContent).not.toMatch(/Not a\.|Not b\.|Click me/);
  });

  it("does not repeat a disagreeing page as also read, also when it is listed twice", async () => {
    await openAll({ sources: [...SOURCES, { title: "Kettle themes again", url: PAGE }], facts: [{ text: "a", source: 0, against: "Not a." }] });
    const also = [...host.querySelectorAll(".st-fact")].slice(1).map((r) => r.textContent);
    expect(also).toEqual(["Also read: Pots, Databricks docs"]);
  });

  it("takes another part of a disagreeing page for the same page, and keeps both links as they are", async () => {
    const part = { title: "Kettle details", url: `${PAGE}#details` };
    for (const [first, second] of [[part, SOURCES[0]], [SOURCES[0], part]]) {
      await openAll({ sources: [first, SOURCES[1], second, { title: "Kettle view", url: `${PAGE}?view=x` }], facts: [{ text: "a", source: 0, against: "Not a." }] });
      const rows = [...host.querySelectorAll(".st-fact")];
      expect(rows[0].querySelector("a")!.href).toBe(first.url);
      expect(rows.slice(1).map((r) => r.textContent)).toEqual(["Also read: Pots, Databricks docs", "Also read: Kettle view, Microsoft Learn"]);
      closePost(host);
    }
  });

  it("shows nothing new on an older server", async () => {
    live = false;
    await open({ sources: undefined, facts: undefined, first_comment_text: undefined, check: undefined });
    expect(host.textContent).not.toContain("Facts and sources");
    expect(button()).toBeNull();
  });
});

describe("the fold", () => {
  const FOUND = [{ text: "Kettles hold water", source: 0 }, { text: "Pots shine", source: 1 }];
  const MISSING = { text: "Pots sing", source: null };
  const AGAINST = { text: "Kettles are cold", source: 0, against: "Kettles are hot." };
  const done = { state: "done", at: "2026-12-22T19:00:00Z", stale: false, hashtags: ["#Kettles"] };
  const counts = () => [...host.querySelectorAll(".st-facts-n > span")].map((n) => n.textContent);
  const shown = () => [...host.querySelectorAll(".st-fact")].map((n) => n.className.replace("st-fact is-", ""));

  it("opens on the facts to check, with every count in the heading", async () => {
    await open({ sources: SOURCES, facts: [...FOUND, MISSING, AGAINST] });
    expect(counts()).toEqual(["2 found", "1 to check", "docs disagree"]);
    expect(q(".st-facts-n .is-err").textContent).toBe("docs disagree");
    expect([k("facts").getAttribute("aria-expanded"), shown()]).toEqual(["true", ["warn", "err"]]);
    expect(k("facts-all").textContent).toBe("Show the 2 with a source");
    k("facts-all").click();
    expect(shown()).toEqual(["warn", "err", "ok", "ok"]);
    expect([k("facts-all").textContent, k("facts-all").getAttribute("aria-expanded")]).toEqual(["Hide the 2 with a source", "true"]);
  });

  it("is folded when every fact has a source, and the check stays in reach", async () => {
    await open({ sources: SOURCES, facts: FOUND, check: done });
    expect([k("facts").getAttribute("aria-expanded"), shown(), counts()]).toEqual(["false", [], ["2 found"]]);
    expect([words(), k("add-hashtags").disabled, button().disabled]).toEqual(["Checked Dec 22, 11:00 AM.", false, false]);
    k("facts").click();
    expect([shown(), k("facts-all")]).toEqual([["ok", "ok"], null]);
  });

  it("offers no list with a source when there is none, and no heading button without facts", async () => {
    await open({ facts: [MISSING] });
    expect([shown(), counts(), k("facts-all")]).toEqual([["warn"], ["1 to check"], null]);
    await open({ check: done });
    expect(k("facts")).toBeNull();
    expect(button()).not.toBeNull();
  });

  it("stays as it was left through a redraw and a second visit, for this post only", async () => {
    await open({ sources: SOURCES, facts: [...FOUND, MISSING] });
    k("facts").focus();
    k("facts").click();
    expect(document.activeElement).toBe(k("facts"));
    type("Kettles hold water, and tea.");
    expect([k("facts").getAttribute("aria-expanded"), shown(), counts()]).toEqual(["false", [], ["2 found", "1 to check"]]);
    expect(words()).toContain("changed");
    closePost(host);
    await open({ sources: SOURCES, facts: [...FOUND, MISSING] });
    expect(k("facts").getAttribute("aria-expanded")).toBe("false");
    await open({ id: "p2", sources: SOURCES, facts: [...FOUND, MISSING] });
    expect(k("facts").getAttribute("aria-expanded")).toBe("true");
  });

  it("shows the open list at its full height, with no scroll of its own", () => {
    expect(css).toContain("\n.st-facts.is-sourced {");
    expect(css).not.toContain("st-facts-box");
  });
});

describe("the check", () => {
  it("goes from queued over running to done, and never touches the text", async () => {
    await open();
    button().click();
    await flush();
    expect(paths().filter((p) => p === CHECK)).toHaveLength(1);
    expect(words()).toContain("Queued: the check starts at once");
    expect(button().disabled).toBe(true);
    slot = { ...slot, check: { ...slot.check, state: "claimed" } };
    await vi.advanceTimersByTimeAsync(DRAFT_POLL_MS);
    expect(words()).toContain("Checking the text now");
    slot = { ...slot, sources: SOURCES, facts: [{ text: "Kettles hold water", source: 0 }], first_comment_text: `Sources:\nKettle themes: ${PAGE}`, check: { state: "done", error: null, at: "2026-12-22T20:01:00Z", stale: false, hashtags: ["#Kettles", "#Water"] } };
    await vi.advanceTimersByTimeAsync(DRAFT_POLL_MS);
    expect(words()).toContain("Checked");
    expect(box().value).toBe("Kettles hold water.");
    expect(q('[data-step="comment"]').textContent).toContain("1 source");
    q<HTMLButtonElement>('[data-k="add-hashtags"]').click();
    expect(box().value).toBe("Kettles hold water.\n\n#Kettles #Water");
    expect(q('[data-k="add-hashtags"]')).toBeNull();
    expect(words()).toContain("Checked"); // its own hashtags do not make it out of date
    const reads = paths().length;
    await vi.advanceTimersByTimeAsync(DRAFT_POLL_MS * 3);
    expect(paths().length - reads).toBeLessThanOrEqual(1); // the save; the polling is over
  });

  it("saves typed text first, then checks it", async () => {
    await open({ draft: { text: "From the box.", topic: null, by: "auto", edited: false } });
    expect(button()).toBeNull(); // the box checked its own draft
    type("My own words.");
    button().click();
    await flush();
    const order = paths();
    expect(order.indexOf("/v1/ae/social/draft")).toBeGreaterThan(-1);
    expect(order.indexOf("/v1/ae/social/draft")).toBeLessThan(order.indexOf(CHECK));
  });

  it("asks for nothing when the text could not be saved", async () => {
    await open();
    refuse["/v1/ae/social/draft"] = 500;
    type("My own words.");
    button().click();
    await flush();
    expect(paths()).not.toContain(CHECK);
    expect(q(".sv-ed-status").textContent).toContain("Not checked");
    expect(box().value).toBe("My own words.");
    expect(button().disabled).toBe(false);
  });

  it("says when the text changed since, as typed here or as the server knows", async () => {
    const check = { state: "done", error: null, at: "2026-12-22T19:00:00Z", stale: false, hashtags: [] };
    await open({ check, sources: SOURCES, facts: [{ text: "a", source: 0 }] });
    expect(words()).toContain("Checked");
    type("Kettles hold tea.");
    expect(words()).toBe("The text changed since this check. Check it again.");
    closePost(host);
    resetSavers();
    await open({ check: { ...check, stale: true }, facts: [{ text: "a", source: null }] });
    expect(words()).toContain("The text changed since this check");
  });

  describe("on a text edited after its check", () => {
    const READ = "Kettles hold water.";
    const OLD = "The text changed since this check. Check it again.";
    const SAVE = "/v1/ae/social/draft";
    const checked = { check: { state: "done", error: null, at: "2026-12-22T19:00:00Z", stale: false, hashtags: [] }, sources: SOURCES, facts: [{ text: "a", source: 0 }], first_comment_text: `Sources:\nKettle themes: ${PAGE}` };
    /** A server that says for every read whether the text it holds is the one that was checked, as the real one does. */
    const judge = (hold: Promise<void> | null = null) => {
      const base = request.getMockImplementation() as (call: any) => Promise<any>;
      request.mockImplementation(async (call: any) => {
        if (call.path === SAVE && hold) await hold;
        const answer = await base(call);
        const stale = slot.draft.text !== READ;
        if (slot.check?.state === "done") slot = { ...slot, check: { ...slot.check, stale }, first_comment_text: stale ? "" : checked.first_comment_text };
        return answer.ok ? { ...answer, body: structuredClone(slot) } : answer;
      });
    };
    const pause = async () => { await vi.advanceTimersByTimeAsync(AUTOSAVE_MS); await flush(); };

    it("stays out of date once the edit is saved, through later edits and a reload, until the checked text is back", async () => {
      judge();
      await open(checked);
      expect(words()).toContain("Checked");
      for (const text of ["Kettles hold tea.", "Kettles hold tea and soup."]) {
        type(text);
        await pause();
        expect(slot.draft.text).toBe(text);
        expect(words()).toBe(OLD);
      }
      expect(q('[data-step="comment"]')).toBeNull(); // the old text's pages are not offered for the comment
      type(READ);
      await pause();
      expect(words()).toContain("Checked");
      type("Kettles hold tea.");
      await pause();
      closePost(host);
      resetSavers();
      await open({ ...slot });
      expect(words()).toBe(OLD);
    });

    it("does not put a late answer about older words on the checked text", async () => {
      judge();
      await open(checked);
      const base = request.getMockImplementation() as (call: any) => Promise<any>;
      let land = () => undefined as void;
      const late = new Promise<void>((done) => { land = done; });
      let reads = 0;
      request.mockImplementation(async (call: any) => {
        const answer = await base(call); // what the server holds now, told later
        if (call.path === "/v1/ae/social/slot" && ++reads === 1) await late;
        return answer;
      });
      type("Kettles hold tea.");
      await pause();
      expect(reads).toBe(1);
      type(READ);
      await pause();
      land();
      await flush();
      expect(words()).toContain("Checked");
      expect(q('[data-step="comment"]')).not.toBeNull();
    });

    it("stays out of date when the read after the save fails, and reads again", async () => {
      await open(checked);
      refuse["/v1/ae/social/slot"] = 500;
      type("Kettles hold tea.");
      await pause();
      expect(words()).toBe(OLD);
      refuse = {};
      const reads = paths().length;
      await vi.advanceTimersByTimeAsync(DRAFT_POLL_MS);
      expect(paths().length).toBeGreaterThan(reads);
    });

    it("waits for a save on its way before it asks for a check", async () => {
      let land = () => undefined as void;
      judge(new Promise<void>((done) => { land = done; }));
      await open(checked);
      type("Kettles hold tea.");
      await pause();
      expect(paths()).toContain(SAVE);
      button().click();
      await flush();
      expect(paths()).not.toContain(CHECK);
      land();
      await flush();
      expect(paths().filter((p) => p === CHECK)).toHaveLength(1);
    });

    it("asks for no check when the save on its way fails", async () => {
      let land = () => undefined as void;
      judge(new Promise<void>((done) => { land = done; }));
      await open(checked);
      refuse[SAVE] = 500;
      type("Kettles hold tea.");
      await pause();
      button().click();
      land();
      await flush();
      expect(paths()).not.toContain(CHECK);
      expect(q(".sv-ed-status").textContent).toContain("Not checked");
    });
  });

  it("says why a check failed and offers it again", async () => {
    await open({ check: { state: "failed", error: "the pages did not load", at: null, stale: false, hashtags: [] } });
    expect(words()).toBe("The check did not finish: the pages did not load.");
    expect(button().textContent).toBe("Check again");
    refuse[CHECK] = 409;
    button().click();
    await flush();
    expect(q(".sv-ed-status").textContent).toContain("Could not ask for a check");
    expect(button().disabled).toBe(false);
  });

  it("puts hashtags on the last line when that has only hashtags", () => {
    expect(withHashtags("Text\n\n#a1", ["#b1"])).toBe("Text\n\n#a1 #b1");
    expect(withHashtags("Text \n", ["#b1", "#c1"])).toBe("Text\n\n#b1 #c1");
  });
});

describe("the first comment", () => {
  it("is copied as the server gives it, and the step names what is in it", async () => {
    const text = `Open this diagram and build your own: https://example.com/d\n\nSources:\nKettle themes: ${PAGE}\nPots: https://docs.databricks.com/pots`;
    await open({ first_comment_text: text, diagram_steps: { url: "https://example.com/d" } });
    expect(q('[data-step="comment"]').textContent).toContain("The diagram's link and 2 sources");
    q<HTMLButtonElement>('[data-k="step-comment"]').click();
    await flush();
    expect(copied.copyText).toHaveBeenCalledWith(text);
  });

  it("has no step when the server says there is none, and follows a newly picked picture", () => {
    expect(firstComment(post())).toBeNull();
    const s = post({ first_comment_text: `Open this diagram and build your own: https://example.com/d\n\nSources:\nPots: ${PAGE}`, diagram_steps: undefined });
    relinkComment(s);
    expect(s.first_comment_text).toBe(`Sources:\nPots: ${PAGE}`);
    expect(firstComment(s)?.sub).toBe("1 source");
  });
});

describe("the first comment's length", () => {
  const long = (n: number) => `Page ${n}: https://docs.databricks.com/${"p".repeat(560)}${n}`;
  const DIAGRAM = "https://example.com/d";
  it("drops sources, last first, when the diagram's link comes in, and never a link", () => {
    const s = post({ first_comment_text: `Sources:\n${long(1)}\n${long(2)}`, diagram_steps: { url: DIAGRAM } });
    expect([...s.first_comment_text].length).toBeLessThanOrEqual(1250);
    relinkComment(s);
    expect(s.first_comment_text).toBe(`Open this diagram and build your own: ${DIAGRAM}\n\nSources:\n${long(1)}`);
    const links = post({ first_comment_text: `Sources:\n${long(1)}`, diagram_steps: { url: `${DIAGRAM}/${"q".repeat(900)}` } });
    relinkComment(links);
    expect(links.first_comment_text).toBe(`Open this diagram and build your own: ${DIAGRAM}/${"q".repeat(900)}`);
  });
});

describe("a draft asked for here", () => {
  it("uses the last kind and count, and only the switch on an older server", async () => {
    const failed = { draft: null, has_draft: false, draft_request: { state: "failed", topic: "Kettles", pictures: true, requested_at: "" } };
    await open(failed);
    q<HTMLButtonElement>('[data-k="retry-draft"]').click();
    await flush();
    const sent = () => request.mock.calls.map(([c]) => c).filter((c) => c.path === "/v1/ae/social/draft-request").at(-1).body;
    expect(sent()).toEqual({ id: "p1", topic: "Kettles", pictures: true, picture_style: "mix", picture_count: 3 });
    closePost(host);
    live = false;
    await open(failed);
    q<HTMLButtonElement>('[data-k="retry-draft"]').click();
    await flush();
    expect(sent()).toEqual({ id: "p1", topic: "Kettles", pictures: true });
  });

  it("asks once more with all that was stored where the row says so, and shows the longer idea once", async () => {
    const note = "Kettles\n\nShow the lid first.";
    for (const state of ["failed", "lost", "expired"]) {
      await open({ draft: null, has_draft: false, draft_request: { state, topic: "Kettles", note, pictures: true, picture_style: "sketch", picture_count: 2, refs: 1, requested_at: "" } });
      expect(q(".st-req-note").textContent).toBe(note);
      expect(q(".st-post-empty").textContent).not.toContain("Kettles");
      q<HTMLButtonElement>('[data-k="retry-draft"]').click();
      await flush();
      expect(request.mock.calls.map(([c]) => c).filter((c) => c.path === "/v1/ae/social/draft-request").at(-1)!.body).toEqual({ id: "p1", again: true });
      closePost(host);
    }
    await open({ draft: null, has_draft: false, draft_request: { state: "failed", topic: "Kettles", note: null, pictures: true, picture_style: "mix", picture_count: 3, refs: 0, requested_at: "" } });
    expect(q(".st-req-note")).toBeNull(); // the topic was all of it
    expect(q(".st-post-empty").textContent).toContain("Kettles");
  });

  it("shows a cancelled draft as cancelled, not as a failure, with Try again", async () => {
    await open({ draft: null, has_draft: false, draft_request: { state: "failed", error: "You cancelled this draft", topic: "Kettles", note: "", refs: 0, picture_style: "mix", picture_count: 3, pictures: true, requested_at: "" } });
    expect(q(".sv-ed-req").textContent).toContain("You cancelled this draft");
    expect(q(".sv-ed-req").textContent).not.toContain("Could not");
    expect(q(".sv-ed-req").className).not.toContain("is-error");
    q<HTMLButtonElement>('[data-k="retry-draft"]').click();
    await flush();
    expect(request.mock.calls.map(([c]) => c).find((c) => c.path === "/v1/ae/social/draft-request").body).toEqual({ id: "p1", again: true });
  });
});
