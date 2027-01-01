// The issue reader (2026-12-11; issueReader.ts): the markdown builder and its security boundary (text nodes only, links
// only to GitHub), the clamp, the reading, read and failed states, the picture blobs and their revoke, and the
// answer that lands after its row closed. Every server call is a fake.
import type { ExtensionContext } from "@omnigent/extension-sdk";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { IssueRead } from "../src/api";
import {
  ageWords,
  askedCount,
  githubUrl,
  hostOf,
  issueOf,
  readerFor,
  releaseReader,
  renderMarkdown,
  resetIssueReader,
  resultSlot,
  setReaderTail,
  sweepReaders,
  takeOn,
  wordsLabel,
} from "../src/issueReader";

const ALLOWED = new Set([
  "DIV", "P", "STRONG", "EM", "DEL", "CODE", "PRE", "UL", "OL", "LI", "INPUT", "BLOCKQUOTE", "TABLE", "THEAD", "TBODY",
  "TR", "TH", "TD", "HR", "A", "BR", "DETAILS", "SUMMARY", "SPAN",
]);
/** A user name in an address, built so no line reads as a mail address. */
const AT = "@";
const ATTRS = new Set(["class", "href", "rel", "target", "title", "type", "disabled", "tabindex", "aria-label", "start"]);

const opened: string[] = [];
const draw = { open: (url: string) => opened.push(url) };
const md = (text: string) => renderMarkdown(text, draw);
// Vitest runs in Node, but this package has no Node types.
type Cpu = { user: number; system: number };
declare const process: { cpuUsage(since?: Cpu): Cpu };

const tags = (node: Element) => [...node.querySelectorAll("*")].map((n) => n.tagName);

/** Every element is of the allowed set, every attribute of the allowed names, and every href a GitHub https address. */
function assertSafe(root: Element): void {
  for (const node of root.querySelectorAll("*")) {
    expect(ALLOWED.has(node.tagName), node.tagName).toBe(true);
    for (const attr of node.attributes) {
      expect(ATTRS.has(attr.name), attr.name).toBe(true);
      if (attr.name === "href") expect(githubUrl(attr.value), attr.value).toBe(attr.value);
    }
  }
}

function issue(fields: Partial<IssueRead> = {}): IssueRead {
  return {
    id: "community:contoso/skins#1",
    url: "https://github.com/contoso/skins/issues/1",
    repo: "contoso/skins",
    number: 1,
    pr: false,
    title: "Add a dark skin",
    state: "open",
    author: { login: "outside-user", bot: false },
    created_at: "2026-12-07T12:00:00Z",
    updated_at: "2026-12-10T11:00:00Z",
    labels: ["enhancement"],
    body: "Please add a dark skin.",
    body_cut: false,
    body_chars: 23,
    tasks: null,
    pictures: [],
    pictures_more: 0,
    replies_total: 0,
    replies: [],
    read_at: "2026-12-11T12:00:00Z",
    ...fields,
  };
}

interface Pending {
  path: string;
  resolve: (answer: { ok: boolean; status: number; body: unknown }) => void;
}

/** A context whose requests wait until the test answers them (`pending`), or answer at once from `answer`. */
function fakeContext(answer?: (path: string) => { ok: boolean; status: number; body: unknown } | undefined) {
  const pending: Pending[] = [];
  const sent: Array<{ method: string; path: string; body?: unknown }> = [];
  const request = vi.fn(({ method, path, body }: { method: string; path: string; body?: unknown }) => {
    sent.push({ method, path, body });
    const now = answer?.(path);
    if (now) return Promise.resolve(now);
    return new Promise((resolve) => pending.push({ path, resolve }));
  });
  const context = { server: { request }, navigation: { openExternal: vi.fn(), openPage: vi.fn() } } as unknown as ExtensionContext;
  return { context, pending, sent, request };
}

const ok = (body: unknown) => ({ ok: true, status: 200, body });
const flush = () => vi.advanceTimersByTimeAsync(0);
const ITEM = { id: "community:contoso/skins#1", url: "https://github.com/contoso/skins/issues/1", source: "community" };

beforeEach(() => {
  resetIssueReader();
  opened.length = 0;
  document.body.replaceChildren();
  vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout", "Date"] });
  vi.setSystemTime(new Date("2026-12-11T12:00:00Z"));
});

afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
});

// ── the markdown builder ───────────────────────────────────────────────────

/** Processor time since `since`, in ms: a busy machine's waits do not count. */
const cpuMs = (since: Cpu) => {
  const used = process.cpuUsage(since);
  return (used.user + used.system) / 1000;
};

describe("the markdown builder", () => {
  it("draws headings as bold lines, paragraphs with GitHub's line breaks, and inline marks", () => {
    const root = md("# Title #\n\nOne **bold** and *it* and _it2_ and ~~gone~~ and `code`.\nNext line");
    expect(root.querySelector("p.ir-h")!.textContent).toBe("Title");
    expect(root.querySelector("strong")!.textContent).toBe("bold");
    expect([...root.querySelectorAll("em")].map((n) => n.textContent)).toEqual(["it", "it2"]);
    expect(root.querySelector("del")!.textContent).toBe("gone");
    expect(root.querySelector("code")!.textContent).toBe("code");
    expect(root.querySelectorAll("p")[1]!.querySelector("br")).not.toBeNull();
    expect(root.querySelector("h1, h2, h3")).toBeNull();
    assertSafe(root);
  });

  it("keeps snake_case words and a lone star as text", () => {
    const root = md("a snake_case_name and 2 * 3 = 6");
    expect(root.querySelector("em")).toBeNull();
    expect(root.textContent).toBe("a snake_case_name and 2 * 3 = 6");
  });

  it("draws fenced code as text, and an unbalanced fence runs to the end", () => {
    const root = md("```js\n<script>alert(1)</script>\n```\nafter\n~~~\nno close <b>x</b>");
    const pres = root.querySelectorAll("pre");
    expect(pres).toHaveLength(2);
    expect(pres[0]!.textContent).toBe("<script>alert(1)</script>");
    expect(pres[1]!.textContent).toBe("no close <b>x</b>");
    expect(root.querySelector("script, b")).toBeNull();
    assertSafe(root);
  });

  it("draws lists, nested lists one level, an ordered start, and task boxes disabled", () => {
    const root = md("- one\n- two\n  - inner\n    - deeper\n- [x] done\n- [ ] open\n\n3. three\n4. four");
    const ul = root.querySelector("ul")!;
    expect(ul.querySelector(":scope > li > ul")).not.toBeNull();
    expect([...ul.querySelectorAll(":scope > li > ul > li")].map((n) => n.textContent)).toEqual(["inner", "deeper"]);
    const boxes = [...root.querySelectorAll<HTMLInputElement>("input")];
    expect(boxes.map((b) => [b.type, b.disabled, b.checked])).toEqual([
      ["checkbox", true, true],
      ["checkbox", true, false],
    ]);
    expect(ul.classList.contains("ir-ck")).toBe(true);
    expect(root.querySelector("ol")!.getAttribute("start")).toBe("3");
    assertSafe(root);
  });

  it("draws block quotes, rules, tables in a scroll wrapper with ragged rows evened, and a details fold closed", () => {
    const root = md(
      "> quoted **bold**\n> > inner\n\n---\n\n| A | B |\n|---|:-:|\n| 1 |\n| 2 | 3 | 4 | 5 |\n\n<details><summary>Logs</summary>\n\nline `x`\n</details>\nafter<br>break",
    );
    expect(root.querySelector("blockquote blockquote")!.textContent).toBe("inner");
    expect(root.querySelector("hr")).not.toBeNull();
    expect(root.querySelector(".ir-tw > table")).not.toBeNull();
    const rows = [...root.querySelectorAll("tbody tr")].map((tr) => [...tr.children].map((td) => td.textContent));
    expect(rows).toEqual([
      ["1", ""],
      ["2", "3"],
    ]);
    const fold = root.querySelector("details")!;
    expect(fold.open).toBe(false);
    expect(fold.querySelector("summary")!.textContent).toBe("Logs");
    expect(fold.querySelector("code")!.textContent).toBe("x");
    expect(root.querySelector("p:last-child br")).not.toBeNull();
    assertSafe(root);
  });

  it("links only https GitHub addresses, opens them through the host, and shows any other address as text and host", () => {
    const root = md(
      "[run](https://github.com/contoso/web/actions/runs/1) [raw](https://raw.githubusercontent.com/a/b/c) [api](https://api.github.com/x) " +
        "[x](https://evil.example/steal) [y](http://github.com/a) [z](javascript:alert(1)) [r](/relative) [d](data:text/html,hi) " +
        `<https://github.com/a/b> https://github.com/c/d. https://evil.example/bare [u](https://user${AT}github.com/a) [p](https://github.com:444/a) [g](https://github.com.evil.example/a)`,
    );
    const links = [...root.querySelectorAll<HTMLAnchorElement>("a")];
    expect(links.map((a) => a.getAttribute("href"))).toEqual([
      "https://github.com/contoso/web/actions/runs/1",
      "https://raw.githubusercontent.com/a/b/c",
      "https://api.github.com/x",
      "https://github.com/a/b",
      "https://github.com/c/d",
    ]);
    const hosts = [...root.querySelectorAll(".ir-host")].map((n) => n.textContent!.trim());
    expect(hosts).toEqual(["evil.example", "github.com", "github.com", "github.com", "github.com.evil.example"]);
    for (const node of root.querySelectorAll("*")) {
      for (const attr of node.attributes) expect(attr.value).not.toMatch(/javascript:|data:|evil\.example|\/relative/);
    }
    links[0]!.click();
    expect(opened).toEqual(["https://github.com/contoso/web/actions/runs/1"]);
    assertSafe(root);
  });

  it("keeps code and emphasis inside a link's text and never nests a link", () => {
    const root = md(
      "[`strategy-advisor.yml`](https://github.com/a/b/actions/runs/1) [**bold** run](https://github.com/a/b) " +
        "[[inner](https://github.com/c)](https://github.com/d) [`off.yml`](https://evil.example/x)",
    );
    const links = [...root.querySelectorAll<HTMLAnchorElement>("a")];
    expect(links[0]!.querySelector("code")!.textContent).toBe("strategy-advisor.yml");
    expect(links[0]!.textContent).toBe("strategy-advisor.yml");
    expect(links[1]!.querySelector("strong")!.textContent).toBe("bold");
    expect(root.querySelector("a a")).toBeNull();
    expect(root.querySelector(".ir-host")!.previousSibling!.textContent).toBe("off.yml");
    assertSafe(root);
  });

  it("shows hostile HTML as its own text and never builds an element from it", () => {
    const hostile = [
      "<script>alert(1)</script>",
      '<img src=x onerror="alert(1)">',
      "<iframe src=https://github.com></iframe>",
      '<a href="javascript:alert(1)">x</a>',
      "<svg onload=alert(1)>",
      "<style>*{display:none}</style>",
      "<p align=center><b>raw</b></p>",
      "[x](javascript:alert(1))",
      "[x](JaVaScRiPt:alert(1))",
      "<details open ontoggle=alert(1)><summary>s</summary>in</details>",
      "<!-- comment --> <br onclick=x>",
    ].join("\n\n");
    const root = md(hostile);
    expect(tags(root).filter((t) => !ALLOWED.has(t))).toEqual([]);
    expect(root.querySelector("script, img, iframe, svg, style, b, a")).toBeNull();
    expect(root.textContent).toContain("<script>alert(1)</script>");
    expect(root.textContent).toContain('<img src=x onerror="alert(1)">');
    for (const node of root.querySelectorAll("*")) {
      for (const attr of node.attributes) expect(attr.name.startsWith("on")).toBe(false);
    }
    expect(root.querySelector("details")!.open).toBe(false);
    assertSafe(root);
  });

  it("draws a 100,000 character line and runs of unclosed marks quickly", () => {
    const inputs = [
      "x".repeat(100_000),
      "*a ".repeat(33_000),
      "**a ".repeat(25_000),
      "`a ``b ".repeat(14_000),
      "[a ".repeat(33_000) + "](https://github.com/x)",
      "<https://a ".repeat(9_000),
      "_x ".repeat(33_000),
      "| a ".repeat(20_000) + "\n" + "|---".repeat(20_000),
      "> ".repeat(30_000) + "deep",
      "<details>".repeat(5_000),
      "https://github.com/" + "a".repeat(100_000),
    ];
    for (const text of inputs) {
      const started = process.cpuUsage();
      const root = md(text);
      expect(cpuMs(started), text.slice(0, 20)).toBeLessThan(1500);
      assertSafe(root);
    }
  });

  it("ignores a closing details tag inside fenced code in the fold", () => {
    const root = md("<details><summary>Example</summary>\n\n```html\n  text\n</details>\n```\nstill inside\n</details>\nafter");
    const fold = root.querySelector("details")!;
    expect(fold.querySelector("pre")!.textContent).toBe("  text\n</details>");
    expect(fold.textContent).toContain("still inside");
    expect(root.lastElementChild!.textContent).toBe("after");
    expect(root.querySelectorAll("details")).toHaveLength(1);
    assertSafe(root);
  });

  it("draws a pipe line over a bare rule as a heading, not a table, and needs a delimiter row as wide as the header", () => {
    expect(md("a | b\n---").querySelector("table")).toBeNull();
    expect(md("a | b | c\n--- | ---\n1 | 2 | 3").querySelector("table")).toBeNull();
    expect(md("a | b\n--- | ---\n1 | 2").querySelector("table")).not.toBeNull();
  });

  it("pairs a link's ]( with the nearest [ before it, so earlier bracket text stays text", () => {
    const root = md("[not a link, and [real](https://github.com/x) after");
    const links = root.querySelectorAll("a");
    expect(links).toHaveLength(1);
    expect(links[0]!.textContent).toBe("real");
    expect(root.textContent).toBe("[not a link, and real after");
  });

  it("draws a line holding a line separator quickly, whatever block it would start", () => {
    const tails = ["\u2028x", "\u2029x"];
    const heads = ["#", "-", "- [ ]", "```", "1."];
    // CPU time, not the clock: a busy runner took 107 ms by the clock (2026-12-16). The short lines
    // take under 20 ms and the long one up to 70; a pattern that goes back over the line takes
    // about 210 ms on a short line and over a second on the long one.
    for (const head of heads) {
      for (const tail of tails) {
        const text = head + " ".repeat(18_000) + tail;
        const started = process.cpuUsage();
        const root = md(text);
        expect(cpuMs(started), JSON.stringify(head + tail)).toBeLessThan(100);
        assertSafe(root);
      }
      const long = head + " " + "y ".repeat(50_000) + "\u2028z";
      const started = process.cpuUsage();
      md(long);
      expect(cpuMs(started), `${head} 100,000`).toBeLessThan(300);
    }
    // The separator ends the line as GitHub reads it.
    const split = md("# Title\u2028body");
    expect(split.querySelector(".ir-h")!.textContent).toBe("Title");
    expect(split.textContent).toContain("body");
  });

  it("keeps a table to 30 columns", () => {
    const root = md(`${"| c ".repeat(60)}|\n${"|---".repeat(60)}|\n${"| v ".repeat(60)}|`);
    expect(root.querySelectorAll("th")).toHaveLength(30);
    expect(root.querySelectorAll("td")).toHaveLength(30);
  });
});

describe("the link rule", () => {
  it("allows https on github.com, its subdomains and githubusercontent.com only", () => {
    expect(githubUrl("https://github.com/a/b/issues/1")).toBe("https://github.com/a/b/issues/1");
    expect(githubUrl("https://gist.github.com/x")).toBe("https://gist.github.com/x");
    expect(githubUrl("https://user-images.githubusercontent.com/x.png")).toBe("https://user-images.githubusercontent.com/x.png");
    for (const bad of [
      "http://github.com/a",
      "https://github.com.evil.example/a",
      "https://evilgithub.com/a",
      "https://notgithubusercontent.com/a",
      "javascript:alert(1)",
      "data:text/html,x",
      "//github.com/a",
      "/a/b",
      `https://user:pw${AT}github.com/a`,
      "https://github.com:8443/a",
      "",
    ]) {
      expect(githubUrl(bad), bad).toBeNull();
    }
    expect(hostOf("https://Evil.Example/a")).toBe("evil.example");
    expect(hostOf("javascript:alert(1)")).toBe("");
  });
});

describe("words", () => {
  it("says the age and the size in plain words", () => {
    const now = Date.parse("2026-12-11T12:00:00Z");
    expect(ageWords("2026-12-07T12:00:00Z", now)).toBe("4 days ago");
    expect(ageWords("2026-12-11T03:00:00Z", now)).toBe("9 hours ago");
    expect(ageWords("2026-12-11T11:59:30Z", now)).toBe("just now");
    expect(wordsLabel(1_284)).toBe("about 1,300 words");
    expect(wordsLabel(87)).toBe("about 87 words");
  });
});

// ── the reader in a row ────────────────────────────────────────────────────

describe("the reader's states", () => {
  it("shows a quiet skeleton while reading, then the issue: byline, body, picture, checklist and replies", async () => {
    const { context, pending } = fakeContext();
    const wrap = readerFor(context, ITEM, "list", draw.open);
    document.body.append(wrap);
    expect(wrap.getAttribute("aria-busy")).toBe("true");
    expect(wrap.querySelector(".ir-skel")).not.toBeNull();
    expect(pending.map((p) => p.path)).toEqual([`/v1/ae/attention/issue?id=${encodeURIComponent(ITEM.id)}`]);
    pending[0]!.resolve(
      ok(
        issue({
          tasks: { done: 1, total: 2 },
          replies_total: 5,
          replies: [{ author: { login: "octo-a", bot: false }, created_at: "2026-12-10T12:00:00Z", body: "<b>Thanks</b>", cut: false }],
        }),
      ),
    );
    await flush();
    expect(wrap.hasAttribute("aria-busy")).toBe(false);
    expect(wrap.querySelector(".ir-by")!.textContent).toContain("outside-user opened this 4 days ago");
    expect([...wrap.querySelectorAll(".ir-tag")].map((n) => n.textContent)).toEqual(["skins #1", "enhancement"]);
    expect(wrap.querySelector(".ir-body")!.textContent).toBe("Please add a dark skin.");
    expect(wrap.querySelector(".ir-side")!.textContent).toContain("1 of 2 ticked");
    expect(wrap.querySelector(".ir-side")!.textContent).toContain("Replies (5)");
    expect(wrap.querySelector(".ir-reply-text")!.textContent).toBe("<b>Thanks</b>");
    expect(wrap.querySelector(".ir-reply-text b")).toBeNull();
  });

  it("says no reply yet on a community issue with no replies, and that a reply would be the first", async () => {
    const { context } = fakeContext(() => ok(issue()));
    const wrap = readerFor(context, ITEM, "list", draw.open);
    await flush();
    expect(wrap.querySelector(".ir-state")!.textContent).toBe("No reply yet");
    expect(wrap.querySelector(".ir-side")!.textContent).toContain("None yet. Yours would be the first.");
  });

  it("shows the server's message and Open on GitHub when the read fails", async () => {
    const message = "GitHub could not be read (Bad Gateway). Open the issue on GitHub, or try again in a minute.";
    const { context } = fakeContext(() => ({ ok: false, status: 502, body: { error: { code: "github", message } } }));
    const wrap = readerFor(context, ITEM, "list", draw.open);
    await flush();
    const fail = wrap.querySelector(".ir-fail")!;
    expect(fail.textContent).toContain(message);
    [...fail.querySelectorAll("button")].find((b) => b.textContent === "Open on GitHub")!.click();
    expect(opened).toEqual([ITEM.url]);
  });

  it("draws a reopened row from memory at once and reads again only after a minute", async () => {
    const { context, request } = fakeContext(() => ok(issue()));
    readerFor(context, ITEM, "list", draw.open);
    await flush();
    releaseReader("list", ITEM.id);
    const again = readerFor(context, ITEM, "list", draw.open);
    expect(again.querySelector(".ir-body")!.textContent).toBe("Please add a dark skin.");
    expect(request).toHaveBeenCalledTimes(1);
    expect(await issueOf(context, ITEM.id)).not.toBeNull();
    expect(request).toHaveBeenCalledTimes(1);
    vi.setSystemTime(new Date("2026-12-11T12:01:01Z"));
    readerFor(context, ITEM, "list", draw.open);
    await flush();
    expect(request).toHaveBeenCalledTimes(2);
  });

  it("keeps two rows' answers apart and drops an answer that lands after its row closed", async () => {
    const { context, pending } = fakeContext();
    const other = { id: "issues:contoso/web#7", url: "https://github.com/contoso/web/issues/7", source: "issues" };
    const a = readerFor(context, ITEM, "list", draw.open);
    const b = readerFor(context, other, "list", draw.open);
    document.body.append(a, b);
    pending[1]!.resolve(ok(issue({ id: other.id, body: "Body B" })));
    pending[0]!.resolve(ok(issue({ body: "Body A" })));
    await flush();
    expect(a.querySelector(".ir-body")!.textContent).toBe("Body A");
    expect(b.querySelector(".ir-body")!.textContent).toBe("Body B");

    resetIssueReader();
    const { context: c2, pending: p2 } = fakeContext();
    const first = readerFor(c2, ITEM, "list", draw.open);
    document.body.replaceChildren(first);
    // The row closes before GitHub answers.
    first.remove();
    sweepReaders();
    p2[0]!.resolve(ok(issue({ body: "Late" })));
    await flush();
    const reopened = readerFor(c2, ITEM, "list", draw.open);
    expect(reopened).not.toBe(first);
    expect(reopened.querySelector(".ir-skel")).not.toBeNull();
    expect(reopened.textContent).not.toContain("Late");
    expect(p2).toHaveLength(2);
  });

  it("keeps the same node across a redraw, so an opened clamp stays open", async () => {
    const long = Array.from({ length: 40 }, (_, i) => `Line ${i} with some words in it.`).join("\n");
    const { context } = fakeContext(() => ok(issue({ body: long, body_cut: true, body_chars: 40_000 })));
    const wrap = readerFor(context, ITEM, "list", draw.open);
    await flush();
    const body = wrap.querySelector(".ir-body")!;
    const more = wrap.querySelector<HTMLButtonElement>(".ir-more")!;
    expect(body.classList.contains("ir-clamp")).toBe(true);
    expect(more.getAttribute("aria-expanded")).toBe("false");
    expect(more.getAttribute("aria-controls")).toBe(body.id);
    expect(more.textContent).toContain("Show the whole issue");
    expect(more.textContent).toContain("words");
    expect(body.lastElementChild!.textContent).toContain("The rest is on GitHub.");
    more.click();
    expect(body.classList.contains("ir-clamp")).toBe(false);
    expect(more.getAttribute("aria-expanded")).toBe("true");
    expect(more.textContent).toBe("Show less");
    expect(readerFor(context, ITEM, "list", draw.open)).toBe(wrap);
    expect(wrap.querySelector(".ir-body")!.classList.contains("ir-clamp")).toBe(false);
    more.click();
    expect(body.classList.contains("ir-clamp")).toBe(true);
  });

  it("keeps an opened clamp across a re-read: an unchanged answer is stored, a changed one redrawn still open", async () => {
    const long = Array.from({ length: 40 }, (_, i) => `Line ${i} with some words in it.`).join("\n");
    let answer = issue({ body: long });
    const { context, request } = fakeContext(() => ok(answer));
    const wrap = readerFor(context, ITEM, "list", draw.open);
    document.body.append(wrap);
    await flush();
    const body = wrap.querySelector(".ir-body")!;
    wrap.querySelector<HTMLButtonElement>(".ir-more")!.click();
    expect(body.classList.contains("ir-clamp")).toBe(false);

    // Past a minute the list redraws: the same answer comes back and nothing is rebuilt.
    vi.setSystemTime(new Date("2026-12-11T12:01:01Z"));
    answer = issue({ body: long, read_at: "2026-12-11T12:01:01Z" });
    readerFor(context, ITEM, "list", draw.open);
    await flush();
    expect(request).toHaveBeenCalledTimes(2);
    expect(wrap.querySelector(".ir-body")).toBe(body);
    expect(body.classList.contains("ir-clamp")).toBe(false);
    expect(wrap.querySelector(".ir-more")!.getAttribute("aria-expanded")).toBe("true");

    // An edited issue is drawn again, and what the person opened stays open.
    vi.setSystemTime(new Date("2026-12-11T12:02:02Z"));
    answer = issue({ body: `${long}\nOne more line.`, updated_at: "2026-12-11T12:02:00Z", read_at: "2026-12-11T12:02:02Z" });
    readerFor(context, ITEM, "list", draw.open);
    await flush();
    const redrawn = wrap.querySelector(".ir-body")!;
    expect(redrawn).not.toBe(body);
    expect(redrawn.textContent).toContain("One more line.");
    expect(redrawn.classList.contains("ir-clamp")).toBe(false);
    expect(wrap.querySelector(".ir-more")!.getAttribute("aria-expanded")).toBe("true");
  });

  it("measures the first answer for the clamp, and again when the reader's width changes", async () => {
    let height = 800;
    const observers: Array<{ cb: (entries: Array<{ contentRect: { width: number } }>) => void; gone: boolean }> = [];
    vi.stubGlobal("requestAnimationFrame", (cb: (t: number) => void) => {
      cb(0);
      return 0;
    });
    vi.stubGlobal(
      "ResizeObserver",
      class {
        entry: { cb: (entries: Array<{ contentRect: { width: number } }>) => void; gone: boolean };
        constructor(cb: (entries: Array<{ contentRect: { width: number } }>) => void) {
          this.entry = { cb, gone: false };
          observers.push(this.entry);
        }
        observe(): void {}
        disconnect(): void {
          this.entry.gone = true;
        }
      },
    );
    const spy = vi.spyOn(HTMLElement.prototype, "scrollHeight", "get").mockImplementation(function (this: HTMLElement) {
      return this.classList.contains("ir-body") ? height : 0;
    });
    try {
      // Few characters, but a tall table: the clamp comes from the measured height, not the length.
      const table = `| A |\n|---|\n${Array.from({ length: 10 }, (_, i) => `| ${i} |`).join("\n")}`;
      const { context } = fakeContext(() => ok(issue({ body: table })));
      const wrap = readerFor(context, ITEM, "list", draw.open);
      document.body.append(wrap);
      await flush();
      expect(wrap.querySelector(".ir-body")!.classList.contains("ir-clamp")).toBe(true);
      expect(wrap.querySelector<HTMLButtonElement>(".ir-more")!.hidden).toBe(false);
      // The window widens and the text fits: the clamp and its button go.
      height = 200;
      observers[0]!.cb([{ contentRect: { width: 900 } }]);
      expect(wrap.querySelector(".ir-body")!.classList.contains("ir-clamp")).toBe(false);
      expect(wrap.querySelector<HTMLButtonElement>(".ir-more")!.hidden).toBe(true);
      wrap.remove();
      sweepReaders();
      expect(observers[0]!.gone).toBe(true);
    } finally {
      spy.mockRestore();
      vi.unstubAllGlobals();
    }
  });

  it("counts an answer's age from the server's read_at, and from receipt when read_at is unusable", async () => {
    let readAt = "2026-12-11T11:59:01Z";
    const { context, request } = fakeContext(() => ok(issue({ read_at: readAt })));
    readerFor(context, ITEM, "list", draw.open);
    await flush();
    // The server read it 59 seconds ago: two seconds on, it is a minute old and is read again.
    vi.setSystemTime(new Date("2026-12-11T12:00:02Z"));
    readerFor(context, ITEM, "list", draw.open);
    await flush();
    expect(request).toHaveBeenCalledTimes(2);
    // A read_at ahead of the page's clock counts from receipt.
    readAt = "2026-12-11T13:00:00Z";
    vi.setSystemTime(new Date("2026-12-11T12:01:10Z"));
    readerFor(context, ITEM, "list", draw.open);
    await flush();
    expect(request).toHaveBeenCalledTimes(3);
    vi.setSystemTime(new Date("2026-12-11T12:01:40Z"));
    readerFor(context, ITEM, "list", draw.open);
    await flush();
    expect(request).toHaveBeenCalledTimes(3);
  });

  it("draws an answer whose only change is a reply's text, with the clamp still open", async () => {
    const long = Array.from({ length: 40 }, (_, i) => `Line ${i} with some words in it.`).join("\n");
    const reply = (body: string) => ({ author: { login: "helper", bot: false }, created_at: "2026-12-10T10:00:00Z", body, cut: false });
    let answer = issue({ body: long, replies_total: 1, replies: [reply("First words.")] });
    const { context, request } = fakeContext(() => ok(answer));
    const wrap = readerFor(context, ITEM, "list", draw.open);
    document.body.append(wrap);
    await flush();
    wrap.querySelector<HTMLButtonElement>(".ir-more")!.click();
    expect(wrap.querySelector(".ir-reply-text")!.textContent).toBe("First words.");

    // Same edit time, same reply count: only the reply's text changed.
    vi.setSystemTime(new Date("2026-12-11T12:01:01Z"));
    answer = issue({ body: long, replies_total: 1, replies: [reply("Edited words.")], read_at: "2026-12-11T12:01:01Z" });
    readerFor(context, ITEM, "list", draw.open);
    await flush();
    expect(request).toHaveBeenCalledTimes(2);
    expect(wrap.querySelector(".ir-reply-text")!.textContent).toBe("Edited words.");
    expect(wrap.querySelector(".ir-body")!.classList.contains("ir-clamp")).toBe(false);
    expect(wrap.querySelector(".ir-more")!.getAttribute("aria-expanded")).toBe("true");
  });

  it("asks once per floor when the server's clock is behind, however often the list redraws", async () => {
    // Every answer says the server read it two minutes before the page's now.
    const { context, request } = fakeContext(() => ok(issue({ read_at: new Date(Date.now() - 120_000).toISOString() })));
    readerFor(context, ITEM, "list", draw.open);
    await flush();
    expect(request).toHaveBeenCalledTimes(1);
    for (const ms of [1, 2, 3, 5_000, 9_999]) {
      vi.setSystemTime(new Date(Date.parse("2026-12-11T12:00:00Z") + ms));
      readerFor(context, ITEM, "list", draw.open);
      expect(await issueOf(context, ITEM.id)).not.toBeNull();
      await flush();
    }
    expect(request).toHaveBeenCalledTimes(1);
    vi.setSystemTime(new Date("2026-12-11T12:00:10Z"));
    readerFor(context, ITEM, "list", draw.open);
    await flush();
    expect(request).toHaveBeenCalledTimes(2);
  });

  it("keeps focus on a body link across an edited answer, and inside the reader when the link is gone", async () => {
    const link = "See [the guide](https://github.com/contoso/skins/wiki) first.";
    let answer = issue({ body: `${link}\n\nPlease add a dark skin.` });
    const { context } = fakeContext(() => ok(answer));
    const wrap = readerFor(context, ITEM, "list", draw.open);
    document.body.append(wrap);
    await flush();
    wrap.querySelector<HTMLAnchorElement>("a.ir-link")!.focus();

    vi.setSystemTime(new Date("2026-12-11T12:01:01Z"));
    answer = issue({ body: `${link}\n\nPlease add a dark skin, and a light one.`, updated_at: "2026-12-11T12:01:00Z", read_at: "2026-12-11T12:01:01Z" });
    readerFor(context, ITEM, "list", draw.open);
    await flush();
    expect(wrap.querySelector(".ir-body")!.textContent).toContain("a light one");
    const active = document.activeElement as HTMLAnchorElement;
    expect(active.matches("a.ir-link")).toBe(true);
    expect(active.getAttribute("href")).toBe("https://github.com/contoso/skins/wiki");
    expect(wrap.contains(active)).toBe(true);

    vi.setSystemTime(new Date("2026-12-11T12:02:02Z"));
    answer = issue({ body: "Please add a dark skin.", updated_at: "2026-12-11T12:02:00Z", read_at: "2026-12-11T12:02:02Z" });
    readerFor(context, ITEM, "list", draw.open);
    await flush();
    expect(wrap.querySelector("a.ir-link")).toBeNull();
    expect(document.activeElement).not.toBe(document.body);
    expect(wrap.contains(document.activeElement)).toBe(true);
  });

  it("asks once per floor after a failed re-read, however often the list redraws", async () => {
    let failing = false;
    const { context, request } = fakeContext(() =>
      failing ? { ok: false, status: 503, body: { error: { code: "github", message: "GitHub refused the read" } } } : ok(issue()),
    );
    const wrap = readerFor(context, ITEM, "list", draw.open);
    await flush();
    expect(request).toHaveBeenCalledTimes(1);
    // A minute on, the re-read fails: the answer already drawn stays.
    failing = true;
    vi.setSystemTime(new Date("2026-12-11T12:01:00Z"));
    readerFor(context, ITEM, "list", draw.open);
    await flush();
    expect(request).toHaveBeenCalledTimes(2);
    expect(wrap.querySelector(".ir-body")!.textContent).toContain("Please add a dark skin.");
    for (const ms of [1, 2, 3, 5_000, 9_999]) {
      vi.setSystemTime(new Date(Date.parse("2026-12-11T12:01:00Z") + ms));
      readerFor(context, ITEM, "list", draw.open);
      await flush();
    }
    expect(request).toHaveBeenCalledTimes(2);
    vi.setSystemTime(new Date("2026-12-11T12:01:10Z"));
    readerFor(context, ITEM, "list", draw.open);
    await flush();
    expect(request).toHaveBeenCalledTimes(3);
  });

  it("keeps a fold open across an edited answer so a link in it keeps focus, and focus in the reader when it is gone", async () => {
    const fold = "<details><summary>Steps</summary>\n\nSee [the guide](https://github.com/contoso/skins/wiki).\n</details>";
    let answer = issue({ body: `${fold}\n\nPlease add a dark skin.` });
    const { context } = fakeContext(() => ok(answer));
    const wrap = readerFor(context, ITEM, "list", draw.open);
    document.body.append(wrap);
    await flush();
    wrap.querySelector<HTMLDetailsElement>(".ir-body details")!.open = true;
    wrap.querySelector<HTMLAnchorElement>(".ir-body details a.ir-link")!.focus();

    vi.setSystemTime(new Date("2026-12-11T12:01:01Z"));
    answer = issue({ body: `${fold}\n\nPlease add a dark skin, and a light one.`, updated_at: "2026-12-11T12:01:00Z", read_at: "2026-12-11T12:01:01Z" });
    readerFor(context, ITEM, "list", draw.open);
    await flush();
    expect(wrap.querySelector(".ir-body")!.textContent).toContain("a light one");
    expect(wrap.querySelector<HTMLDetailsElement>(".ir-body details")!.open).toBe(true);
    expect((document.activeElement as HTMLElement).matches(".ir-body details a.ir-link")).toBe(true);

    vi.setSystemTime(new Date("2026-12-11T12:02:02Z"));
    answer = issue({ body: "Please add a dark skin.", updated_at: "2026-12-11T12:02:00Z", read_at: "2026-12-11T12:02:02Z" });
    readerFor(context, ITEM, "list", draw.open);
    await flush();
    expect(wrap.querySelector(".ir-body details")).toBeNull();
    expect(document.activeElement).not.toBe(document.body);
    expect(wrap.contains(document.activeElement)).toBe(true);
  });

  const FAIL = { ok: false, status: 502, body: { error: { code: "github", message: "GitHub refused the read" } } };

  it("asks again when a row whose first read failed is reopened after the floor, and not before", async () => {
    const { context, request } = fakeContext(() => FAIL);
    const wrap = readerFor(context, ITEM, "list", draw.open);
    await flush();
    expect(request).toHaveBeenCalledTimes(1);
    expect(wrap.querySelector(".ir-fail")).not.toBeNull();

    // Reopened 2 s later: the floor holds, the error shows, nothing is sent.
    releaseReader("list", ITEM.id);
    vi.setSystemTime(new Date("2026-12-11T12:00:02Z"));
    const soon = readerFor(context, ITEM, "list", draw.open);
    await flush();
    expect(request).toHaveBeenCalledTimes(1);
    expect(soon.querySelector(".ir-fail")).not.toBeNull();

    // Reopened 11 s after the first ask: a new request goes out and the reading state shows while it runs.
    releaseReader("list", ITEM.id);
    vi.setSystemTime(new Date("2026-12-11T12:00:11Z"));
    const { context: slow, request: slowRequest } = fakeContext();
    const later = readerFor(slow, ITEM, "list", draw.open);
    expect(slowRequest).toHaveBeenCalledTimes(1);
    expect(later.querySelector(".ir-fail")).toBeNull();
    expect(later.getAttribute("aria-busy")).toBe("true");
  });

  it("keeps the minute's pace for a reader that stays mounted after a failed first read", async () => {
    const { context, request } = fakeContext(() => FAIL);
    readerFor(context, ITEM, "list", draw.open);
    await flush();
    vi.setSystemTime(new Date("2026-12-11T12:00:30Z"));
    readerFor(context, ITEM, "list", draw.open);
    await flush();
    expect(request).toHaveBeenCalledTimes(1);
    vi.setSystemTime(new Date("2026-12-11T12:01:00Z"));
    readerFor(context, ITEM, "list", draw.open);
    await flush();
    expect(request).toHaveBeenCalledTimes(2);
  });

  it("keeps the last request time while a failure is held, and none when the failure lands after the row closed", async () => {
    const { context } = fakeContext(() => FAIL);
    readerFor(context, ITEM, "list", draw.open);
    await flush();
    releaseReader("list", ITEM.id);
    expect(askedCount()).toBe(1);

    // A read that fails after its row closed holds no failure, so nothing keeps its request time.
    const other = { ...ITEM, id: "community:contoso/skins#2", url: "https://github.com/contoso/skins/issues/2" };
    const slow = fakeContext();
    readerFor(slow.context, other, "list", draw.open);
    releaseReader("list", other.id);
    slow.pending[0].resolve(FAIL);
    await flush();
    expect(askedCount()).toBe(1);
  });

  /** A first read that fails at 12:00:00, then a retry at 12:00:11 left pending; returns what the tests need. */
  async function pendingRetry() {
    let calls = 0;
    const fake = fakeContext(() => (++calls === 1 ? FAIL : undefined));
    readerFor(fake.context, ITEM, "list", draw.open);
    await flush();
    releaseReader("list", ITEM.id);
    vi.setSystemTime(new Date("2026-12-11T12:00:11Z"));
    const wrap = readerFor(fake.context, ITEM, "list", draw.open);
    expect(fake.request).toHaveBeenCalledTimes(2);
    expect(wrap.getAttribute("aria-busy")).toBe("true");
    return { ...fake, wrap };
  }

  it("keeps the reading state on a redraw and in a second place while the early retry is out, then shows its failure", async () => {
    const { context, request, pending, wrap } = await pendingRetry();
    vi.setSystemTime(new Date("2026-12-11T12:00:12Z"));
    readerFor(context, ITEM, "list", draw.open);
    expect(wrap.getAttribute("aria-busy")).toBe("true");
    expect(wrap.querySelector(".ir-fail")).toBeNull();
    const second = readerFor(context, ITEM, "pane", draw.open);
    expect(second.getAttribute("aria-busy")).toBe("true");
    expect(second.querySelector(".ir-fail")).toBeNull();
    expect(request).toHaveBeenCalledTimes(2);
    pending[0].resolve({ ok: false, status: 502, body: { error: { code: "github", message: "Still refused" } } });
    await flush();
    for (const node of [wrap, second]) {
      expect(node.querySelector(".ir-fail")!.textContent).toContain("Still refused");
      expect(node.getAttribute("aria-busy")).toBeNull();
    }
  });

  it("shows the issue in both places when the early retry succeeds", async () => {
    const { context, pending, wrap } = await pendingRetry();
    vi.setSystemTime(new Date("2026-12-11T12:00:12Z"));
    const second = readerFor(context, ITEM, "pane", draw.open);
    pending[0].resolve(ok(issue()));
    await flush();
    for (const node of [wrap, second]) expect(node.querySelector(".ir-body")!.textContent).toBe("Please add a dark skin.");
  });

  it("drops the last request time of failed, closed items once the floor has passed, and not before", async () => {
    const { context } = fakeContext(() => FAIL);
    const ids = Array.from({ length: 25 }, (_, n) => `community:contoso/skins#${n + 1}`);
    for (const [n, id] of ids.entries()) {
      readerFor(context, { ...ITEM, id, url: `https://github.com/contoso/skins/issues/${n + 1}` }, "list", draw.open);
    }
    await flush();
    for (const id of ids) releaseReader("list", id);
    vi.setSystemTime(new Date("2026-12-11T12:00:02Z"));
    sweepReaders();
    expect(askedCount()).toBe(25);
    vi.setSystemTime(new Date("2026-12-11T12:00:11Z"));
    sweepReaders();
    expect(askedCount()).toBe(0);
  });

  it("keeps the last request time of an item with a mounted reader or a held answer across a sweep", async () => {
    const { context } = fakeContext((path) => (path.includes("%232") || path.includes("#2") ? ok(issue({ id: "community:contoso/skins#2", number: 2 })) : FAIL));
    const mounted = { ...ITEM };
    const answered = { ...ITEM, id: "community:contoso/skins#2", url: "https://github.com/contoso/skins/issues/2" };
    document.body.append(readerFor(context, mounted, "list", draw.open));
    readerFor(context, answered, "list", draw.open);
    await flush();
    releaseReader("list", answered.id);
    vi.setSystemTime(new Date("2026-12-11T12:00:20Z"));
    sweepReaders();
    expect(askedCount()).toBe(2);
  });

  /** A body of folds, each `[summary, text]`, with a closing line. */
  const folds = (...parts: Array<[string, string]>) =>
    parts.map(([summary, text]) => `<details><summary>${summary}</summary>\n\n${text}\n</details>`).join("\n\n") + "\n\nEnd.";
  const openStates = (wrap: HTMLElement) => [...wrap.querySelectorAll<HTMLDetailsElement>(".ir-body details")].map((d) => d.open);

  /** Draw *first*, run *setUp* on the drawn reader, then redraw with *second* a minute on. */
  async function redraw(first: string, setUp: (wrap: HTMLElement) => void, second: string): Promise<HTMLElement> {
    let answer = issue({ body: first });
    const { context } = fakeContext(() => ok(answer));
    const wrap = readerFor(context, ITEM, "list", draw.open);
    document.body.append(wrap);
    await flush();
    setUp(wrap);
    vi.setSystemTime(new Date("2026-12-11T12:01:01Z"));
    answer = issue({ body: second, updated_at: "2026-12-11T12:01:00Z", read_at: "2026-12-11T12:01:01Z" });
    readerFor(context, ITEM, "list", draw.open);
    await flush();
    return wrap;
  }
  const openAt = (n: number) => (wrap: HTMLElement) => {
    wrap.querySelectorAll<HTMLDetailsElement>(".ir-body details")[n]!.open = true;
  };

  it("keeps a fold open when another fold is inserted above it, and the new fold closed", async () => {
    const wrap = await redraw(folds(["A", "alpha"], ["B", "beta"]), openAt(1), folds(["New", "fresh"], ["A", "alpha"], ["B", "beta"]));
    expect(openStates(wrap)).toEqual([false, false, true]);
  });

  it("keeps a fold open when the fold above it is removed", async () => {
    const wrap = await redraw(folds(["A", "alpha"], ["B", "beta"]), openAt(1), folds(["B", "beta"]));
    expect(openStates(wrap)).toEqual([true]);
  });

  it("keeps the same fold open among folds with one summary and different text", async () => {
    const wrap = await redraw(folds(["Logs", "first log"], ["Logs", "second log"]), openAt(1), folds(["Logs", "second log"]));
    expect(openStates(wrap)).toEqual([true]);
  });

  it("closes a fold whose own text changed", async () => {
    const wrap = await redraw(folds(["A", "alpha"]), openAt(0), folds(["A", "alpha, edited"]));
    expect(openStates(wrap)).toEqual([false]);
  });

  it("keeps the count of open folds among identical folds", async () => {
    const wrap = await redraw(folds(["A", "same"], ["A", "same"]), openAt(0), folds(["A", "same"], ["A", "same"]));
    expect(openStates(wrap)).toEqual([true, false]);
  });

  it("keeps no request times for readers that are gone, released or swept", async () => {
    const { context, pending } = fakeContext();
    const ids = Array.from({ length: 20 }, (_, n) => `community:contoso/skins#${n + 1}`);
    for (const [n, id] of ids.entries()) {
      const wrap = readerFor(context, { ...ITEM, id, url: `https://github.com/contoso/skins/issues/${n + 1}` }, "list", draw.open);
      document.body.append(wrap);
    }
    expect(askedCount()).toBe(20);
    // Half close by release, half leave the page and are swept, all before GitHub answers.
    for (const id of ids.slice(0, 10)) releaseReader("list", id);
    document.body.replaceChildren();
    sweepReaders();
    for (const [n, wait] of pending.entries()) wait.resolve(ok(issue({ id: ids[n], number: n + 1 })));
    await flush();
    expect(askedCount()).toBe(0);
  });

  it("puts the table's about line and history at the foot of the side column", async () => {
    const { context } = fakeContext(() => ok(issue()));
    const wrap = readerFor(context, ITEM, "list", draw.open);
    setReaderTail(wrap, [document.createElement("p"), null]);
    expect(wrap.querySelectorAll(".ir-tail > p")).toHaveLength(1);
  });
});

describe("pictures", () => {
  const PNG = btoa("\x89PNG-part-0") ;
  it("reads the parts through the bridge into one blob, shows it, enlarges it in place, and revokes it when the row closes", async () => {
    const created: string[] = [];
    const revoked: string[] = [];
    let made = 0;
    vi.stubGlobal("URL", Object.assign(URL, {
      createObjectURL: vi.fn(() => {
        made += 1;
        const url = `blob:issue-${made}`;
        created.push(url);
        return url;
      }),
      revokeObjectURL: vi.fn((url: string) => revoked.push(url)),
    }));
    const { context, sent } = fakeContext((path) => {
      if (path.startsWith("/v1/ae/attention/issue?")) return ok(issue({ pictures: [{ n: 0, alt: "a screenshot" }, { n: 1, alt: "" }], pictures_more: 2 }));
      const part = Number(new URL(`https://x${path}`).searchParams.get("part"));
      return ok({ type: "image/png", size: 30, parts: 2, part, data: PNG });
    });
    const wrap = readerFor(context, ITEM, "list", draw.open);
    document.body.append(wrap);
    await flush();
    await flush();
    const pics = sent.filter((c) => c.path.startsWith("/v1/ae/attention/issue/picture"));
    expect(pics.map((c) => c.path)).toEqual([
      `/v1/ae/attention/issue/picture?id=${encodeURIComponent(ITEM.id)}&n=0&part=0`,
      `/v1/ae/attention/issue/picture?id=${encodeURIComponent(ITEM.id)}&n=0&part=1`,
    ]);
    const img = wrap.querySelector<HTMLImageElement>(".ir-thumb img")!;
    expect(img.getAttribute("src")).toBe("blob:issue-1");
    expect(img.alt).toBe("a screenshot");
    expect(wrap.querySelector(".ir-pics h4")!.textContent).toBe("Pictures in the issue (4)");
    expect(wrap.querySelector(".ir-count")!.textContent).toBe("+1");
    expect(wrap.querySelector(".ir-pics")!.textContent).toContain("2 more on GitHub");
    for (const node of wrap.querySelectorAll("img")) expect(node.getAttribute("src")!.startsWith("blob:")).toBe(true);
    wrap.querySelector<HTMLButtonElement>(".ir-thumb")!.click();
    await flush();
    expect(wrap.querySelector(".ir-big")!.hasAttribute("hidden")).toBe(false);
    expect(wrap.querySelector(".ir-big img")!.getAttribute("src")).toMatch(/^blob:/);
    expect(wrap.querySelector(".ir-big")!.textContent).toContain("Picture 1 of 2");
    wrap.remove();
    sweepReaders();
    expect(revoked.sort()).toEqual(created.sort());
  });

  /** URL.createObjectURL and revokeObjectURL recorded. */
  function blobUrls() {
    const created: string[] = [];
    const revoked: string[] = [];
    vi.stubGlobal("URL", Object.assign(URL, {
      createObjectURL: vi.fn(() => {
        const url = `blob:issue-${created.length + 1}`;
        created.push(url);
        return url;
      }),
      revokeObjectURL: vi.fn((url: string) => revoked.push(url)),
    }));
    return { created, revoked };
  }
  const partOf = (path: string) => Number(new URL(`https://x${path}`).searchParams.get("part"));

  it("reads a picture again when a newer answer arrives for an edited issue", async () => {
    blobUrls();
    let answer = issue({ pictures: [{ n: 0, alt: "old" }] });
    const { context, sent } = fakeContext((path) =>
      path.startsWith("/v1/ae/attention/issue?") ? ok(answer) : ok({ type: "image/png", size: 3, parts: 1, part: partOf(path), data: PNG }),
    );
    const wrap = readerFor(context, ITEM, "list", draw.open);
    document.body.append(wrap);
    await flush();
    await flush();
    const pics = () => sent.filter((c) => c.path.startsWith("/v1/ae/attention/issue/picture"));
    expect(pics()).toHaveLength(1);
    vi.setSystemTime(new Date("2026-12-11T12:01:01Z"));
    answer = issue({ pictures: [{ n: 0, alt: "new" }], updated_at: "2026-12-11T12:00:30Z", read_at: "2026-12-11T12:01:01Z" });
    readerFor(context, ITEM, "list", draw.open);
    await flush();
    await flush();
    expect(pics()).toHaveLength(2);
    expect(wrap.querySelector<HTMLImageElement>(".ir-thumb img")!.alt).toBe("new");
    // A reopened row of the same edit reads nothing again.
    releaseReader("list", ITEM.id);
    readerFor(context, ITEM, "list", draw.open);
    await flush();
    expect(pics()).toHaveLength(2);
  });

  it("gives no URL to a picture that lands after its row closed and reopened, and revokes every URL it made", async () => {
    const { created, revoked } = blobUrls();
    // The issue answers at once; picture parts wait in pending until the test lets them go.
    const { context, pending } = fakeContext((path) =>
      path.startsWith("/v1/ae/attention/issue?") ? ok(issue({ pictures: [{ n: 0, alt: "x" }] })) : undefined,
    );
    const release = () => {
      for (const p of pending) p.resolve(ok({ type: "image/png", size: 3, parts: 1, part: 0, data: PNG }));
    };
    const first = readerFor(context, ITEM, "list", draw.open);
    document.body.append(first);
    await flush();
    first.remove();
    sweepReaders();
    const again = readerFor(context, ITEM, "list", draw.open);
    document.body.append(again);
    await flush();
    release();
    await flush();
    await flush();
    expect(created).toHaveLength(1);
    expect(again.querySelector(".ir-thumb img")!.getAttribute("src")).toBe(created[0]);
    again.remove();
    sweepReaders();
    expect(revoked.sort()).toEqual(created.sort());
  });

  it("revokes the large picture's URL when it closes or steps to the next, never the thumbnail's", async () => {
    const { created, revoked } = blobUrls();
    const { context } = fakeContext((path) =>
      path.startsWith("/v1/ae/attention/issue?")
        ? ok(issue({ pictures: [{ n: 0, alt: "a" }, { n: 1, alt: "b" }] }))
        : ok({ type: "image/png", size: 3, parts: 1, part: partOf(path), data: PNG }),
    );
    const wrap = readerFor(context, ITEM, "list", draw.open);
    document.body.append(wrap);
    await flush();
    await flush();
    const thumbUrl = wrap.querySelector(".ir-thumb img")!.getAttribute("src")!;
    wrap.querySelector<HTMLButtonElement>(".ir-thumb")!.click();
    await flush();
    const big0 = wrap.querySelector(".ir-big img")!.getAttribute("src")!;
    const next = [...wrap.querySelectorAll<HTMLButtonElement>(".ir-big-head button")].find((b) => b.textContent === "Next")!;
    next.click();
    expect(revoked).toEqual([big0]);
    await flush();
    const big1 = wrap.querySelector(".ir-big img")!.getAttribute("src")!;
    wrap.querySelector<HTMLButtonElement>(".ir-big-close")!.click();
    expect(revoked).toEqual([big0, big1]);
    expect(revoked).not.toContain(thumbUrl);
    expect(created).toHaveLength(3);
  });

  it("says Picture not shown with Open on GitHub when a picture fails, and never sets a GitHub address on an img", async () => {
    const { context } = fakeContext((path) => {
      if (path.startsWith("/v1/ae/attention/issue?")) return ok(issue({ pictures: [{ n: 0, alt: "x" }] }));
      return { ok: false, status: 502, body: { error: { code: "x", message: "the image host sent image/svg+xml, not a jpeg or png" } } };
    });
    const wrap = readerFor(context, ITEM, "list", draw.open);
    await flush();
    await flush();
    expect(wrap.querySelector(".ir-picfail")!.textContent).toBe("Picture not shown. Open on GitHub.");
    expect(wrap.querySelector("img")).toBeNull();
  });

  it("refuses a picture whose type is not png or jpeg", async () => {
    const { context } = fakeContext((path) => {
      if (path.startsWith("/v1/ae/attention/issue?")) return ok(issue({ pictures: [{ n: 0, alt: "x" }] }));
      return ok({ type: "image/svg+xml", size: 3, parts: 1, part: 0, data: btoa("<svg/>") });
    });
    const wrap = readerFor(context, ITEM, "list", draw.open);
    await flush();
    await flush();
    expect(wrap.querySelector("img")).toBeNull();
    expect(wrap.querySelector(".ir-picfail")).not.toBeNull();
  });
});

describe("Take it on", () => {
  it("sends one request however often it is clicked, and fills the row's result line", async () => {
    const { context, pending, sent } = fakeContext();
    const openLot = vi.fn();
    const slot = resultSlot(ITEM.id, openLot);
    document.body.append(slot);
    const errors: string[] = [];
    const first = takeOn(context, ITEM.id, (m) => errors.push(m));
    void takeOn(context, ITEM.id, (m) => errors.push(m));
    expect(sent.filter((c) => c.method === "POST")).toHaveLength(1);
    expect(sent[0]).toEqual({ method: "POST", path: "/v1/ae/attention/take-on", body: { id: ITEM.id } });
    pending[0]!.resolve(ok({ outcome: "filed", task_id: "t-1", title: "Add a dark skin" }));
    await first;
    expect(slot.getAttribute("role")).toBe("status");
    expect(slot.textContent).toContain("Parked: Add a dark skin is in the Parking Lot, with this issue linked. No slot taken.");
    [...slot.querySelectorAll("button")].find((b) => b.textContent === "Open the Parking Lot")!.click();
    expect(openLot).toHaveBeenCalledTimes(1);
    expect(errors).toEqual([]);
  });

  it("says an existing task is already there, shows warnings, and hands an error to the row", async () => {
    const { context } = fakeContext(() => ok({ outcome: "exists", task_id: "t-1", title: "Add a dark skin", warnings: ["The issue link did not attach."] }));
    const slot = resultSlot(ITEM.id, vi.fn());
    document.body.append(slot);
    await takeOn(context, ITEM.id, vi.fn());
    expect(slot.textContent).toContain("Already in the Parking Lot: Add a dark skin.");
    expect(slot.textContent).toContain("The issue link did not attach.");

    resetIssueReader();
    const message = "task-store did not file it: down. Nothing was filed; try again.";
    const { context: bad } = fakeContext(() => ({ ok: false, status: 503, body: { error: { code: "x", message } } }));
    const errors: string[] = [];
    await takeOn(bad, ITEM.id, (m) => errors.push(m));
    expect(errors).toEqual([message]);
  });
});
