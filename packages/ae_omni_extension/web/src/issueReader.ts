// The issue reader (2026-12-11): the opened row of a GitHub issue (sources `issues` and `community`) shows the
// issue itself under its toolbar, so it can be read before anyone acts on it, and a community request can be taken
// on into the Parking Lot. The owner voted for option A, "issue under its row".
//
// Security boundary: the issue's text is written by outside people. The body is drawn from text nodes only
// (document.createElement and textContent): never innerHTML, never insertAdjacentHTML, never a markdown library.
// A small set of markdown forms is drawn (headings as bold lines, paragraphs, bold, italic, strikethrough, inline
// and fenced code, lists one level deep, task boxes, block quotes, tables, rules, links, <details> folds, <br>);
// any other HTML tag is shown as its text and unknown syntax falls back to plain text. A link is drawn only when its
// address is https on github.com, a github.com subdomain or a githubusercontent.com host; every other address is
// shown as its text and its bare host in grey, not clickable, and no other address is ever set on an element.
// Pictures come from the server in base64 parts and are shown from a blob: URL; their GitHub address never
// reaches the page.
//
// Why the reader node is kept per row: the table rebuilds every row on each draw, and a fresh reader would lose
// the opened clamp, the enlarged picture and its blob. The same node moves into the rebuilt row and is released
// when its row closes (sweepReaders, after each draw).

import type { ExtensionContext } from "@omnigent/extension-sdk";
import {
  describeError,
  fetchIssue,
  fetchIssuePicture,
  AeRequestError,
  takeOnIssue,
  type IssueRead,
  type TakeOnResult,
} from "./api";
import { el } from "./dom";
import { chevronIcon, closeIcon, photoIcon } from "./icons";
import { confirmStart, StartAbandoned, STILL_STARTING, StartUnconfirmed } from "./startConfirm";

// ── markdown, as text nodes ────────────────────────────────────────────────

/** Opens a checked GitHub address through the page's external-open call. */
export interface Draw {
  open: (url: string) => void;
}

/** Block quotes, folds and inline marks nest at most this deep; deeper is plain text. */
const MAX_DEPTH = 4;
/** A table keeps at most this many columns. */
const MAX_COLS = 30;
/** A link's text and address are at most this long; longer is plain text. */
const LINK_TEXT_MAX = 1000;
const LINK_URL_MAX = 2048;
const ESCAPABLE = "\\`*_{}[]()#+-.!|<>~";

/** The address itself when *raw* is https on an allowed GitHub host, else null. */
export function githubUrl(raw: string): string | null {
  const text = raw.trim();
  // A relative address, a scheme of its own or a protocol-relative one never parse without a base.
  if (!/^https:\/\//i.test(text)) return null;
  let url: URL;
  try {
    url = new URL(text);
  } catch {
    return null;
  }
  if (url.protocol !== "https:" || url.username || url.password || url.port) return null;
  const host = url.hostname.toLowerCase();
  const ok = host === "github.com" || host.endsWith(".github.com") || host.endsWith(".githubusercontent.com");
  return ok ? url.href : null;
}

/** The bare host of an address, or "" when it has none. */
export function hostOf(raw: string): string {
  try {
    const url = new URL(raw.trim());
    return /^https?:$/.test(url.protocol) ? url.hostname.toLowerCase() : "";
  } catch {
    return "";
  }
}

/** A link's text keeps its code and emphasis marks (never a nested link): `[\`file.yml\`](url)` reads as code. */
function link(label: string, raw: string, parent: Node, draw: Draw, depth = MAX_DEPTH): void {
  const url = githubUrl(raw);
  if (url) {
    const node = el("a", { class: "ir-link", href: url, rel: "noreferrer noopener", target: "_blank", title: `Open ${url} on GitHub` });
    if (label && label !== raw) inline(label, node, draw, depth, true);
    else node.textContent = label || url;
    node.addEventListener("click", (event) => {
      event.preventDefault();
      draw.open(url);
    });
    parent.appendChild(node);
    return;
  }
  if (label && label !== raw) inline(label, parent, draw, depth, true);
  else parent.appendChild(document.createTextNode(label || raw));
  const host = hostOf(raw);
  if (host && label) parent.appendChild(el("span", { class: "ir-host", title: "Not a GitHub address, so it is not a link" }, ` ${host}`));
}

/**
 * Inline marks of one line into *parent*. Linear in the line's length: a search for a closing mark remembers where
 * it looked, so many unclosed marks never rescan the line.
 */
function inline(src: string, parent: Node, draw: Draw, depth: number, inLink = false): void {
  let buf = "";
  const flush = (): void => {
    if (buf) parent.appendChild(document.createTextNode(buf));
    buf = "";
  };
  const memo = new Map<string, { from: number; at: number }>();
  const find = (needle: string, from: number): number => {
    const held = memo.get(needle);
    if (held && from >= held.from && (held.at < 0 || from <= held.at)) return held.at;
    const at = src.indexOf(needle, from);
    memo.set(needle, { from, at });
    return at;
  };
  const n = src.length;
  let i = 0;
  while (i < n) {
    const c = src[i];
    if (c === "\\" && i + 1 < n && ESCAPABLE.includes(src[i + 1])) {
      buf += src[i + 1];
      i += 2;
      continue;
    }
    if (c === "`") {
      let j = i;
      while (j < n && src[j] === "`") j += 1;
      const run = src.slice(i, j);
      const k = find(run, j);
      if (k < 0) {
        buf += run;
        i = j;
        continue;
      }
      flush();
      let code = src.slice(j, k);
      if (code.length > 2 && code.startsWith(" ") && code.endsWith(" ")) code = code.slice(1, -1);
      parent.appendChild(el("code", {}, code));
      i = k + run.length;
      continue;
    }
    if (c === "<") {
      const br = /^<br\s*\/?>/i.exec(src.slice(i, i + 8));
      if (br) {
        flush();
        parent.appendChild(el("br"));
        i += br[0].length;
        continue;
      }
      if (!inLink && (src.startsWith("<https://", i) || src.startsWith("<http://", i))) {
        const end = find(">", i);
        const url = end > 0 && end - i <= LINK_URL_MAX ? src.slice(i + 1, end) : "";
        if (url && !/\s/.test(url)) {
          flush();
          link(url, url, parent, draw);
          i = end + 1;
          continue;
        }
      }
      buf += c;
      i += 1;
      continue;
    }
    if (c === "[" && !inLink) {
      const close = find("](", i + 1);
      // A later [ before the ]( is the label's real start: this one stays text, so earlier words never join the link.
      const inner = close > i ? find("[", i + 1) : -1;
      if (close > i && !(inner >= 0 && inner < close) && close - i <= LINK_TEXT_MAX) {
        const end = find(")", close + 2);
        if (end > close && end - close <= LINK_URL_MAX) {
          let target = src.slice(close + 2, end).trim();
          const space = target.search(/\s/);
          if (space >= 0) target = target.slice(0, space);
          if (target.startsWith("<") && target.endsWith(">")) target = target.slice(1, -1);
          flush();
          link(src.slice(i + 1, close), target, parent, draw, depth + 1);
          i = end + 1;
          continue;
        }
      }
      buf += c;
      i += 1;
      continue;
    }
    if (!inLink && (c === "h" || c === "H") && (i === 0 || /[\s(]/.test(src[i - 1])) && /^https?:\/\//i.test(src.slice(i, i + 8))) {
      let j = i;
      while (j < n && j - i < LINK_URL_MAX && !/[\s<]/.test(src[j])) j += 1;
      let url = src.slice(i, j);
      const trail = /[.,;:!?)\]'"]+$/.exec(url);
      if (trail) url = url.slice(0, url.length - trail[0].length);
      if (githubUrl(url)) {
        flush();
        link(url, url, parent, draw);
      } else {
        buf += url;
      }
      i += url.length;
      continue;
    }
    if (c === "*" || c === "_" || c === "~") {
      const double = src[i + 1] === c;
      const mark = double ? c + c : c;
      const start = i + mark.length;
      const tag = c === "~" ? (double ? "del" : "") : double ? "strong" : "em";
      const wordy = c === "_" && i > 0 && /\w/.test(src[i - 1]);
      if (tag && depth < MAX_DEPTH && start < n && !/\s/.test(src[start]) && !wordy) {
        const k = find(mark, start);
        const after = src[k + mark.length] ?? "";
        if (k > start && !/\s/.test(src[k - 1]) && !(c === "_" && /\w/.test(after))) {
          flush();
          const node = el(tag as "strong");
          inline(src.slice(start, k), node, draw, depth + 1, inLink);
          parent.appendChild(node);
          i = k + mark.length;
          continue;
        }
      }
      buf += mark;
      i += mark.length;
      continue;
    }
    buf += c;
    i += 1;
  }
  flush();
}

/** Lines of a paragraph, joined by line breaks as GitHub draws them. */
function inlineLines(lines: string[], parent: Node, draw: Draw): void {
  lines.forEach((line, index) => {
    if (index > 0) parent.appendChild(el("br"));
    inline(line.trim(), parent, draw, 0);
  });
}

const indentOf = (line: string): number => {
  let n = 0;
  for (const ch of line) {
    if (ch === " ") n += 1;
    else if (ch === "\t") n += 4;
    else break;
  }
  return n;
};

// The s flag lets a trailing (.*) take every character to the end, so a line holding a character . would not match
// (U+2028, U+2029) can never make $ fail and send the engine back over the line (a freeze an outside person could cause).
const FENCE = /^ {0,3}(`{3,}|~{3,})(.*)$/s;
const LIST = /^([ \t]*)([-*+]|\d{1,9}[.)])(?:[ \t]+(.*))?$/s;
const TASK = /^\[([ xX])\](?:[ \t]+(.*))?$/s;

function isRule(line: string): boolean {
  if (indentOf(line) > 3) return false;
  const bare = line.replace(/[ \t]/g, "");
  return bare.length >= 3 && /^(?:-+|\*+|_+)$/.test(bare);
}

function isHeading(line: string): RegExpExecArray | null {
  return /^ {0,3}(#{1,6})(?:[ \t]+(.*))?$/s.exec(line);
}

/** The heading's text without a closing run of #. */
function headingText(raw: string): string {
  let text = raw.trimEnd();
  let end = text.length;
  while (end > 0 && text[end - 1] === "#") end -= 1;
  if (end < text.length && (end === 0 || text[end - 1] === " " || text[end - 1] === "\t")) text = text.slice(0, end);
  return text.trim();
}

/** Cells of a table line, split on pipes that are not escaped. */
function cellsOf(line: string): string[] {
  let text = line.trim();
  if (text.startsWith("|")) text = text.slice(1);
  if (text.endsWith("|") && !text.endsWith("\\|")) text = text.slice(0, -1);
  const cells: string[] = [];
  let cur = "";
  for (let i = 0; i < text.length; i += 1) {
    const ch = text[i];
    if (ch === "\\" && text[i + 1] === "|") {
      cur += "|";
      i += 1;
    } else if (ch === "|") {
      cells.push(cur.trim());
      cur = "";
    } else {
      cur += ch;
    }
  }
  cells.push(cur.trim());
  return cells;
}

function isDelimiterRow(line: string | undefined): boolean {
  if (line === undefined || !line.includes("-")) return false;
  const cells = cellsOf(line);
  return cells.length > 0 && cells.every((cell) => /^:?-+:?$/.test(cell));
}

/** A table starts here: a line with a pipe over a delimiter row with as many cells as it has (GitHub's rule). */
function isTableStart(line: string, next: string | undefined): boolean {
  return line.includes("|") && isDelimiterRow(next) && cellsOf(next as string).length === cellsOf(line).length;
}

function startsBlock(line: string, next: string | undefined): boolean {
  return (
    FENCE.test(line) ||
    Boolean(isHeading(line)) ||
    isRule(line) ||
    /^ {0,3}>/.test(line) ||
    LIST.test(line) ||
    /^\s*<details[\s>]/i.test(line) ||
    isTableStart(line, next)
  );
}

/** One list item's content: a task box when it starts with [ ] or [x]. */
function listItem(content: string, draw: Draw): HTMLLIElement {
  const task = TASK.exec(content);
  const li = el("li");
  if (task) {
    li.classList.add("ir-task");
    const box = el("input", { type: "checkbox", disabled: true, tabindex: "-1", "aria-label": task[1] === " " ? "Not done" : "Done" });
    box.checked = task[1] !== " ";
    li.append(box);
    const text = el("span");
    inline(task[2] ?? "", text, draw, 0);
    li.append(text);
  } else {
    inline(content, li, draw, 0);
  }
  return li;
}

/** Find the end of a <details> block starting at line *start*: its inner text, and the line after it. */
function detailsOf(lines: string[], start: number): { inner: string; summary: string; next: number; after: string } | null {
  let open = 0;
  const buf: string[] = [];
  let after = "";
  let j = start;
  let closed = false;
  // A fenced code example inside the fold may show a <details> tag: tags between fences are text.
  let fence = "";
  for (; j < lines.length && !closed; j += 1) {
    const line = lines[j];
    if (j > start) {
      if (fence) {
        const end = /^ {0,3}(`{3,}|~{3,})[ \t]*$/.exec(line);
        if (end && end[1][0] === fence[0] && end[1].length >= fence.length) fence = "";
        buf.push(line);
        continue;
      }
      const opens = FENCE.exec(line);
      if (opens && !(opens[1][0] === "`" && opens[2].includes("`"))) {
        fence = opens[1];
        buf.push(line);
        continue;
      }
    }
    const low = line.toLowerCase();
    let pos = 0;
    let cut = -1;
    for (;;) {
      const o = low.indexOf("<details", pos);
      const c = low.indexOf("</details>", pos);
      if (o < 0 && c < 0) break;
      if (o >= 0 && (c < 0 || o < c)) {
        open += 1;
        pos = o + 8;
      } else {
        open -= 1;
        pos = c + 10;
        if (open <= 0) {
          cut = c;
          break;
        }
      }
    }
    if (cut >= 0) {
      buf.push(line.slice(0, cut));
      after = line.slice(cut + 10);
      closed = true;
    } else {
      buf.push(line);
    }
  }
  const text = buf.join("\n");
  const tagAt = text.toLowerCase().indexOf("<details");
  const tagEnd = tagAt >= 0 ? text.indexOf(">", tagAt) : -1;
  if (tagEnd < 0) return null;
  let inner = text.slice(tagEnd + 1);
  let summary = "Details";
  const low = inner.toLowerCase();
  const s = low.indexOf("<summary");
  if (s >= 0 && !inner.slice(0, s).trim()) {
    const sEnd = inner.indexOf(">", s);
    const e = sEnd >= 0 ? low.indexOf("</summary>", sEnd) : -1;
    if (e >= 0) {
      summary = inner.slice(sEnd + 1, e).trim() || summary;
      inner = inner.slice(e + 10);
    }
  }
  return { inner, summary, next: j, after };
}

function blocks(lines: string[], parent: HTMLElement, draw: Draw, depth: number): void {
  let para: string[] = [];
  const flush = (): void => {
    if (!para.length) return;
    const p = el("p");
    inlineLines(para, p, draw);
    parent.appendChild(p);
    para = [];
  };
  let i = 0;
  while (i < lines.length) {
    const line = lines[i];
    if (!line.trim()) {
      flush();
      i += 1;
      continue;
    }
    // Setext heading: a paragraph line underlined with = or -.
    if (para.length && /^ {0,3}(=+|-+)[ \t]*$/.test(line)) {
      const p = el("p", { class: "ir-h" });
      inlineLines(para, p, draw);
      para = [];
      parent.appendChild(p);
      i += 1;
      continue;
    }
    const fence = FENCE.exec(line);
    if (fence && !(fence[1][0] === "`" && fence[2].includes("`"))) {
      flush();
      const mark = fence[1];
      const body: string[] = [];
      i += 1;
      while (i < lines.length) {
        const end = /^ {0,3}(`{3,}|~{3,})[ \t]*$/.exec(lines[i]);
        i += 1;
        if (end && end[1][0] === mark[0] && end[1].length >= mark.length) break;
        body.push(lines[i - 1]);
      }
      parent.appendChild(el("pre", { class: "ir-pre" }, el("code", {}, body.join("\n"))));
      continue;
    }
    const heading = isHeading(line);
    if (heading) {
      flush();
      const p = el("p", { class: "ir-h" });
      inline(headingText(heading[2] ?? ""), p, draw, 0);
      parent.appendChild(p);
      i += 1;
      continue;
    }
    if (isRule(line)) {
      flush();
      parent.appendChild(el("hr"));
      i += 1;
      continue;
    }
    if (/^\s*<details[\s>]/i.test(line)) {
      const found = detailsOf(lines, i);
      if (found) {
        flush();
        if (depth >= MAX_DEPTH) {
          parent.appendChild(el("p", {}, `${found.summary} ${found.inner}`.trim()));
        } else {
          const summary = el("summary");
          inline(found.summary, summary, draw, 0);
          const inner = el("div", { class: "ir-fold-in" });
          blocks(found.inner.split("\n"), inner, draw, depth + 1);
          parent.appendChild(el("details", { class: "ir-fold" }, summary, inner));
        }
        i = found.next;
        if (found.after.trim()) lines = [...lines.slice(0, i), found.after, ...lines.slice(i)];
        continue;
      }
    }
    if (/^ {0,3}>/.test(line)) {
      flush();
      const inner: string[] = [];
      while (i < lines.length && /^ {0,3}>/.test(lines[i])) {
        inner.push(lines[i].replace(/^ {0,3}> ?/, ""));
        i += 1;
      }
      const quote = el("blockquote");
      if (depth >= MAX_DEPTH) inlineLines(inner, quote, draw);
      else blocks(inner, quote, draw, depth + 1);
      parent.appendChild(quote);
      continue;
    }
    if (isTableStart(line, lines[i + 1])) {
      flush();
      const head = cellsOf(line).slice(0, MAX_COLS);
      const cols = head.length;
      const tr = el("tr");
      for (const cell of head) {
        const th = el("th");
        inline(cell, th, draw, 0);
        tr.appendChild(th);
      }
      const tbody = el("tbody");
      i += 2;
      while (i < lines.length && lines[i].trim() && lines[i].includes("|")) {
        const cells = cellsOf(lines[i]).slice(0, cols);
        while (cells.length < cols) cells.push("");
        const row = el("tr");
        for (const cell of cells) {
          const td = el("td");
          inline(cell, td, draw, 0);
          row.appendChild(td);
        }
        tbody.appendChild(row);
        i += 1;
      }
      parent.appendChild(el("div", { class: "ir-tw" }, el("table", {}, el("thead", {}, tr), tbody)));
      continue;
    }
    const item = LIST.exec(line);
    if (item && !(para.length && !/^[-*+]|^1[.)]/.test(item[2]))) {
      flush();
      const base = indentOf(item[1]);
      const ordered = /\d/.test(item[2]);
      const list = el(ordered ? "ol" : "ul");
      if (ordered && Number.parseInt(item[2], 10) !== 1) list.setAttribute("start", String(Number.parseInt(item[2], 10)));
      let last: HTMLLIElement | null = null;
      let sub: HTMLElement | null = null;
      let lastNode: HTMLLIElement | null = null;
      while (i < lines.length) {
        const cur = lines[i];
        if (!cur.trim()) {
          const next = lines[i + 1];
          if (next !== undefined && LIST.test(next)) {
            i += 1;
            continue;
          }
          break;
        }
        const m = LIST.exec(cur);
        if (m && !isRule(cur)) {
          const indent = indentOf(m[1]);
          if (indent > base + 1 && last) {
            if (!sub) {
              sub = el(/\d/.test(m[2]) ? "ol" : "ul");
              last.appendChild(sub);
            }
            lastNode = listItem(m[3] ?? "", draw);
            sub.appendChild(lastNode);
            if (lastNode.classList.contains("ir-task")) sub.classList.add("ir-ck");
          } else {
            if (/\d/.test(m[2]) !== ordered) break;
            last = listItem(m[3] ?? "", draw);
            lastNode = last;
            sub = null;
            list.appendChild(last);
            if (last.classList.contains("ir-task")) list.classList.add("ir-ck");
          }
          i += 1;
          continue;
        }
        // A continuation line: indented, or a lazy line that starts no block of its own.
        if (lastNode && (indentOf(cur) > base || !startsBlock(cur, lines[i + 1]))) {
          const target = lastNode.querySelector(":scope > span") ?? lastNode;
          target.appendChild(el("br"));
          inline(cur.trim(), target, draw, 0);
          i += 1;
          continue;
        }
        break;
      }
      parent.appendChild(list);
      continue;
    }
    para.push(line);
    i += 1;
  }
  flush();
}

/** The issue's markdown as elements, built from text nodes only. */
export function renderMarkdown(text: string, draw: Draw): HTMLElement {
  const root = el("div", { class: "ir-md" });
  // U+2028 and U+2029 end a line as GitHub reads them; they never reach a line pattern.
  blocks(text.replace(/\r\n?|[\u2028\u2029]/g, "\n").split("\n"), root, draw, 0);
  return root;
}

// ── words ──────────────────────────────────────────────────────────────────

const DAY = 86_400_000;

/** "4 days ago", "9 hours ago", "just now"; "on Mar 3, 2025" past two months. */
export function ageWords(iso: string, now = Date.now()): string {
  const at = Date.parse(iso);
  if (Number.isNaN(at)) return "";
  const gap = Math.max(0, now - at);
  const minutes = Math.floor(gap / 60_000);
  const plural = (count: number, word: string) => `${count} ${word}${count === 1 ? "" : "s"} ago`;
  if (minutes < 1) return "just now";
  if (minutes < 60) return plural(minutes, "minute");
  const hours = Math.floor(minutes / 60);
  if (hours < 48) return plural(hours, "hour");
  const days = Math.floor(gap / DAY);
  if (days < 60) return plural(days, "day");
  return `on ${new Date(at).toLocaleDateString([], { month: "short", day: "numeric", year: "numeric" })}`;
}

/** "about 1,300 words": exact under 100, to the ten under 1,000, to the hundred past. */
export function wordsLabel(count: number): string {
  const round = count < 100 ? count : count < 1000 ? Math.round(count / 10) * 10 : Math.round(count / 100) * 100;
  return `about ${round.toLocaleString("en-US")} ${round === 1 ? "word" : "words"}`;
}

const initialOf = (login: string): string => (/[A-Za-z0-9]/.exec(login)?.[0] ?? "?").toUpperCase();

// ── state ──────────────────────────────────────────────────────────────────

/** A read is drawn from memory for this long before it is read again (the server holds it as long). */
export const REREAD_MS = 60_000;
/** A held answer is asked for again at most this often when its last re-read failed or it arrived a minute old. */
export const ASK_FLOOR_MS = 10_000;
/** The body shows this much before "Show the whole issue" (style.css .ir-clamp). */
export const CLAMP_PX = 310;
/** Pictures kept in memory as blobs, so reopening a row does not read them again. */
const BLOBS_MAX = 8;
/** Picture parts asked for at once. */
const PARALLEL = 4;
const PICTURE_TYPES = new Set(["image/png", "image/jpeg"]);

interface Held {
  data: IssueRead;
  /** When the server read the issue (its read_at, or receipt). */
  at: number;
  /** When the answer arrived. */
  got: number;
}

interface Failed {
  message: string;
  at: number;
}

interface Mount {
  key: string;
  id: string;
  /** The row's own address, the fallback for Open on GitHub. */
  url: string;
  community: boolean;
  context: ExtensionContext;
  open: (url: string) => void;
  wrap: HTMLElement;
  grid: HTMLElement;
  main: HTMLElement;
  read: HTMLElement;
  tail: HTMLElement;
  big: HTMLElement;
  /** What is drawn now: the answer object, "reading" or the failure. */
  drawn: IssueRead | Failed | "reading" | null;
  expanded: boolean;
  /** The picture shown large, or null. */
  shown: number | null;
  urls: string[];
  /** The large picture's own URL, revoked when it closes or changes (the thumbnail has its own). */
  bigUrl: string | null;
  /** Counts the times the body and side were built: a picture that lands for an older build is dropped. */
  build: number;
  /** Measures the clamp again when the reader's width changes. */
  watch: ResizeObserver | null;
  width: number;
}

const answers = new Map<string, Held>();
const failures = new Map<string, Failed>();
const reading = new Map<string, Promise<void>>();
/** When each item was last asked for, apart from its answer's age. */
const asked = new Map<string, number>();
const mounts = new Map<string, Mount>();
const blobs = new Map<string, Blob>();
const blobLoads = new Map<string, Promise<Blob>>();

/** Forget everything (tests start clean). */
export function resetIssueReader(): void {
  for (const mount of mounts.values()) release(mount);
  answers.clear();
  failures.clear();
  reading.clear();
  asked.clear();
  mounts.clear();
  blobs.clear();
  blobLoads.clear();
  pictureVersions.clear();
  taken.clear();
  taking.clear();
}

const mountsOf = (id: string): Mount[] => [...mounts.values()].filter((mount) => mount.id === id);

function revoke(mount: Mount): void {
  for (const url of mount.urls) URL.revokeObjectURL?.(url);
  mount.urls = [];
  mount.bigUrl = null;
}

/** A reader leaves the page: its picture URLs are revoked and its width is no longer watched. */
function release(mount: Mount): void {
  revoke(mount);
  mount.watch?.disconnect();
  mount.watch = null;
}

/** When the server read the issue, from its read_at; receipt time when that is missing, unreadable or ahead of now. */
export function readTime(data: IssueRead, now = Date.now()): number {
  const at = Date.parse(data.read_at ?? "");
  return Number.isNaN(at) || at > now ? now : at;
}

/** Everything a reader can show of an answer, keys sorted: every field but read_at, the replies' text included. */
function shownOf(data: IssueRead): string {
  const sorted = (_key: string, value: unknown): unknown =>
    value && typeof value === "object" && !Array.isArray(value)
      ? Object.fromEntries(Object.entries(value).sort(([a], [b]) => (a < b ? -1 : a > b ? 1 : 0)))
      : value;
  return JSON.stringify({ ...data, read_at: null }, sorted);
}

/** Nothing a reader shows has changed between two answers. */
function sameIssue(a: IssueRead, b: IssueRead): boolean {
  return shownOf(a) === shownOf(b);
}

/**
 * Whether the held answer is due to be read again: a minute after the server read it. When the last re-read failed,
 * or the answer was already a minute old when it arrived (the server's clock is behind the page's), the last request
 * sets the pace, at most one per :data:`ASK_FLOOR_MS`, so list redraws do not each ask again.
 */
function heldIsDue(id: string, held: Held, now: number): boolean {
  if (now - held.at < REREAD_MS) return false;
  if (held.got - held.at < REREAD_MS && !failures.has(id)) return true;
  return now - (asked.get(id) ?? -Infinity) >= ASK_FLOOR_MS;
}

/**
 * Forget when item *id* was last asked for once nothing needs it: no reader, no held answer, no request out, and no
 * held failure (a reopened row asks again only after :data:`ASK_FLOOR_MS`, so the time outlives the row while the
 * failure does; it goes when a read succeeds and the item is let go).
 */
function forgetAsked(id: string, now = Date.now()): void {
  if (mountsOf(id).length || answers.has(id) || reading.has(id)) return;
  // A held failure keeps the time only while a reopened row would still be held back by it.
  if (failures.has(id) && now - (asked.get(id) ?? -Infinity) < ASK_FLOOR_MS) return;
  asked.delete(id);
}

/** How many items have a last-asked time kept (for tests). */
export const askedCount = (): number => asked.size;

/**
 * The issue of item *id*: from memory when it was read less than a minute ago, else from the server. An answer that
 * lands after every row showing the item closed is dropped.
 */
export function issueOf(context: ExtensionContext, id: string, now = Date.now()): Promise<IssueRead | null> {
  const held = answers.get(id);
  if (held && !heldIsDue(id, held, now)) return Promise.resolve(held.data);
  load(context, id);
  return (reading.get(id) ?? Promise.resolve()).then(() => answers.get(id)?.data ?? null);
}

function load(context: ExtensionContext, id: string): void {
  if (reading.has(id)) return;
  asked.set(id, Date.now());
  const task = fetchIssue(context, id).then(
    (data) => {
      // The row closed while GitHub was read: drop the answer, never draw it in a row that opened since.
      if (!mountsOf(id).length || data.id !== id) return;
      const got = Date.now();
      answers.set(id, { data, at: readTime(data, got), got });
      forgetOlderPictures(id, data.updated_at);
      failures.delete(id);
      for (const mount of mountsOf(id)) drawRead(mount, data);
    },
    (error: unknown) => {
      if (!mountsOf(id).length) return;
      const failed = { message: describeError(error), at: Date.now() };
      failures.set(id, failed);
      // A failed re-read keeps the answer already drawn.
      if (answers.has(id)) return;
      for (const mount of mountsOf(id)) drawFailed(mount, failed);
    },
  );
  const done = task.finally(() => {
    reading.delete(id);
    forgetAsked(id);
  });
  reading.set(id, done);
}

/**
 * The reader for item *id* in one place (the list, the pane or the urgent block): the node already shown there,
 * moved into the rebuilt row, or a new one. It draws from memory at once and reads again only after a minute.
 */
export function readerFor(
  context: ExtensionContext,
  item: { id: string; url: string; source: string },
  place: string,
  open: (url: string) => void,
): HTMLElement {
  const key = `${place}|${item.id}`;
  let mount = mounts.get(key);
  const opened = !mount;
  if (!mount) {
    const main = el("div", { class: "ir-main" });
    const read = el("div", { class: "ir-side-read" });
    const tail = el("div", { class: "ir-tail" });
    const big = el("div", { class: "ir-big", hidden: true });
    const grid = el("div", { class: "ir" }, big, main, el("div", { class: "ir-side" }, read, tail));
    const wrap = el("section", { class: "ir-wrap", "aria-label": "The issue on GitHub", "data-ir": item.id }, grid);
    mount = {
      key,
      id: item.id,
      url: item.url,
      community: item.source === "community",
      context,
      open,
      wrap,
      grid,
      main,
      read,
      tail,
      big,
      drawn: null,
      expanded: false,
      shown: null,
      urls: [],
      bigUrl: null,
      build: 0,
      watch: null,
      width: 0,
    };
    mounts.set(key, mount);
    watchWidth(mount);
  }
  mount.open = open;
  mount.context = context;
  const now = Date.now();
  const held = answers.get(item.id);
  const failed = failures.get(item.id);
  if (held) {
    if (mount.drawn !== held.data) drawRead(mount, held.data);
  } else if (reading.has(item.id) || (!failed && mount.drawn === null)) {
    // A request is out: every mount shows the reading state until it settles, whatever failure is still held.
    if (mount.drawn !== "reading") drawReading(mount);
  } else if (failed) {
    if (mount.drawn !== failed) drawFailed(mount, failed);
  }
  // Opening a row is a deliberate retry of a failed first read, at most one request per floor.
  const retry = opened && !held && failed !== undefined && now - (asked.get(item.id) ?? -Infinity) >= ASK_FLOOR_MS;
  const stale = held ? heldIsDue(item.id, held, now) : !failed || retry || now - failed.at >= REREAD_MS;
  if (stale) {
    if (!held && failed && mount.drawn !== "reading") drawReading(mount);
    load(context, item.id);
  }
  fitLater(mount);
  return mount.wrap;
}

/** Fill the side column's foot (the about line and the history, on a desktop). */
export function setReaderTail(wrap: HTMLElement, nodes: Array<HTMLElement | null>): void {
  wrap.querySelector<HTMLElement>(":scope > .ir > .ir-side > .ir-tail")?.replaceChildren(...nodes.filter((node): node is HTMLElement => Boolean(node)));
}

/** Let go of the reader of item *id* in *place*: its picture URLs are revoked. */
export function releaseReader(place: string, id: string): void {
  const key = `${place}|${id}`;
  const mount = mounts.get(key);
  if (!mount) return;
  release(mount);
  mounts.delete(key);
  forgetAsked(id);
}

/** After a draw: release every reader no longer in the page, and every result line whose row closed. */
export function sweepReaders(): void {
  for (const mount of [...mounts.values()]) {
    if (!mount.wrap.isConnected) {
      release(mount);
      mounts.delete(mount.key);
      forgetAsked(mount.id);
    }
  }
  const now = Date.now();
  for (const id of [...asked.keys()]) forgetAsked(id, now);
  for (const id of [...taken.keys()]) {
    if (![...document.querySelectorAll<HTMLElement>("[data-ir-result]")].some((node) => node.dataset.irResult === id)) taken.delete(id);
  }
}

// ── drawing ────────────────────────────────────────────────────────────────

function openButton(mount: Mount, url: string, label = "Open on GitHub"): HTMLButtonElement {
  const node = el("button", { type: "button", class: "linkish ir-open", title: "Open the issue on GitHub in a new tab" }, label);
  node.addEventListener("click", () => mount.open(url));
  return node;
}

function drawReading(mount: Mount): void {
  revoke(mount);
  mount.build += 1;
  mount.drawn = "reading";
  mount.shown = null;
  mount.big.hidden = true;
  mount.big.replaceChildren();
  mount.wrap.setAttribute("aria-busy", "true");
  const bar = (width: string) => el("span", { class: "ir-skel-bar", style: `width:${width}` });
  mount.main.replaceChildren(
    el(
      "div",
      { class: "ir-skel" },
      el("span", { class: "sr-only" }, "Reading the issue from GitHub."),
      el("div", { class: "ir-skel-by", "aria-hidden": "true" }, el("span", { class: "ir-skel-av" }), bar("38%")),
      el("div", { class: "ir-skel-lines", "aria-hidden": "true" }, bar("92%"), bar("86%"), bar("70%"), bar("88%"), bar("54%")),
    ),
  );
  mount.read.replaceChildren(el("div", { class: "ir-box ir-skel-box", "aria-hidden": "true" }, bar("40%"), bar("80%")));
}

function drawFailed(mount: Mount, failed: Failed): void {
  revoke(mount);
  mount.build += 1;
  mount.drawn = failed;
  mount.shown = null;
  mount.big.hidden = true;
  mount.big.replaceChildren();
  mount.wrap.removeAttribute("aria-busy");
  mount.main.replaceChildren(
    el(
      "div",
      { class: "ir-fail", role: "alert" },
      el("p", {}, el("b", {}, "The issue could not be read. "), failed.message),
      el("p", { class: "ir-dim" }, "The row's actions still work. ", openButton(mount, mount.url), "."),
    ),
  );
  mount.read.replaceChildren();
}

function byline(mount: Mount, data: IssueRead): HTMLElement {
  const login = data.author.login;
  const parts: HTMLElement[] = [
    el("span", { class: "ir-av", "aria-hidden": "true" }, initialOf(login)),
    el("span", { class: "ir-who" }, el("b", {}, login), ` opened this ${data.pr ? "pull request " : ""}${ageWords(data.created_at)}`),
  ];
  if (data.author.bot) parts.push(el("span", { class: "ir-tag" }, "bot"));
  parts.push(el("span", { class: "ir-tag", title: data.repo }, `${data.repo.split("/").pop() ?? data.repo} #${data.number}`));
  for (const label of data.labels) parts.push(el("span", { class: "ir-tag" }, label));
  if (data.state === "closed") parts.push(el("span", { class: "ir-state", title: "Closed on GitHub" }, "Closed"));
  else if (data.state === "merged") parts.push(el("span", { class: "ir-state ok", title: "Merged on GitHub" }, "Merged"));
  else if (mount.community && data.replies_total === 0) parts.push(el("span", { class: "ir-state warn", title: "Nobody has replied on GitHub" }, "No reply yet"));
  return el("div", { class: "ir-by" }, ...parts);
}

const wordCount = (text: string): number => text.split(/\s+/).filter(Boolean).length;

function drawRead(mount: Mount, data: IssueRead): void {
  // A re-read that changed nothing the reader shows is stored, not drawn: the open clamp, picture and focus stay.
  const before = mount.drawn;
  if (before && typeof before === "object" && "body" in before && sameIssue(before, data)) {
    mount.drawn = data;
    return;
  }
  // A changed answer redraws but keeps what the person did: the clamp they opened, the picture they enlarged, focus.
  const focused = markFocus(mount);
  const folds = openFolds(mount.main);
  revoke(mount);
  mount.build += 1;
  mount.drawn = data;
  mount.wrap.removeAttribute("aria-busy");
  const draw: Draw = { open: (url) => mount.open(url) };
  const issueUrl = githubUrl(data.url) ?? mount.url;
  const bodyId = `ir-b-${mount.key.replace(/[^A-Za-z0-9_-]+/g, "-")}`;
  const body = el("div", { class: "ir-body", id: bodyId });
  if (data.body.trim()) body.append(renderMarkdown(data.body, draw));
  else body.append(el("p", { class: "ir-dim" }, "No description."));
  reopenFolds(body, folds);
  if (data.body_cut) {
    body.append(el("p", { class: "ir-cut" }, "The rest is on GitHub. ", openButton(mount, issueUrl, "Open it on GitHub"), "."));
  }
  const words = Math.round(wordCount(data.body) * (data.body_cut && data.body.length ? Math.max(1, data.body_chars / data.body.length) : 1));
  const lines = data.body.split("\n").length;
  const long = data.body.length > 1100 || lines > 16;
  const more = el("button", { type: "button", class: "ir-more", "aria-controls": bodyId, "aria-expanded": "false" });
  const setClamp = (clamped: boolean, open: boolean): void => {
    body.classList.toggle("ir-clamp", clamped && !open);
    more.hidden = !clamped;
    more.setAttribute("aria-expanded", String(open));
    more.title = open ? "Fold the issue's text again" : "Show the whole text of the issue here";
    more.replaceChildren(chevronIcon(), el("b", {}, open ? "Show less" : "Show the whole issue"), open ? "" : el("span", {}, wordsLabel(words)));
    more.classList.toggle("is-open", open);
  };
  more.addEventListener("click", () => {
    mount.expanded = !mount.expanded;
    setClamp(true, mount.expanded);
  });
  setClamp(long, mount.expanded);
  // The real height decides once the body is in the page (a picture-heavy table may be tall in few characters), and
  // again whenever the reader's width changes. scrollHeight is the whole text, clamped or not.
  (body as HTMLElement & { fit?: () => void }).fit = () => {
    if (!body.isConnected) return;
    const full = body.scrollHeight;
    if (!full) return;
    setClamp(full > CLAMP_PX + 40, mount.expanded);
  };
  mount.main.replaceChildren(byline(mount, data), body, more);

  const side: HTMLElement[] = [];
  const count = data.pictures.length + data.pictures_more;
  if (count > 0) side.push(pictureBox(mount, data, count, issueUrl));
  if (data.tasks) {
    side.push(
      el(
        "div",
        { class: "ir-box" },
        el("h4", {}, "Checklist"),
        el("p", {}, `${data.tasks.done} of ${data.tasks.total} ticked`),
      ),
    );
  }
  side.push(repliesBox(mount, data));
  mount.read.replaceChildren(...side);
  if (mount.shown !== null && mount.shown < data.pictures.length) showBig(mount, data, mount.shown, issueUrl, false);
  else hideBig(mount);
  restoreFocus(mount, focused);
  fitLater(mount);
}

type Region = "main" | "read" | "big";

/** Where focus sat inside a reader: its part, what kind of control (tag, class, address or title), which of them. */
interface FocusMark {
  region: Region | null;
  match: string;
  nth: number;
}

const focusMatch = (node: Element): string =>
  `${node.tagName}|${node.getAttribute("class") ?? ""}|${node.getAttribute("href") ?? node.getAttribute("title") ?? ""}`;

const focusable = (node: HTMLElement): boolean => !node.hidden && !(node as HTMLButtonElement).disabled;

function markFocus(mount: Mount): FocusMark | null {
  const active = document.activeElement;
  if (!(active instanceof HTMLElement) || !mount.wrap.contains(active)) return null;
  const match = focusMatch(active);
  for (const region of ["main", "read", "big"] as const) {
    if (!mount[region].contains(active)) continue;
    const nth = [...mount[region].querySelectorAll("*")].filter((node) => focusMatch(node) === match).indexOf(active);
    return { region, match, nth };
  }
  return { region: null, match, nth: -1 };
}

/**
 * Focus that sat in a part the redraw replaced goes back to the same control (the same link by position and address,
 * the same button of the large picture), else the large picture's Close, the clamp button, or the reader itself:
 * never the page.
 */
function restoreFocus(mount: Mount, mark: FocusMark | null): void {
  if (!mark) return;
  const now = document.activeElement;
  if (now instanceof Element && mount.wrap.contains(now)) return;
  const box = mark.region ? mount[mark.region] : null;
  const same = box ? [...box.querySelectorAll<HTMLElement>("*")].filter((node) => focusMatch(node) === mark.match) : [];
  const candidates = [
    same[mark.nth],
    mark.region === "big" && !mount.big.hidden ? mount.big.querySelector<HTMLElement>(".ir-big-close") : null,
    mount.main.querySelector<HTMLElement>(".ir-more"),
  ];
  // A control the browser will not focus (inside a closed fold, say) passes to the next; the reader itself is last.
  for (const node of candidates) {
    if (!node || !focusable(node)) continue;
    node.focus({ preventScroll: true });
    if (document.activeElement === node) return;
  }
  mount.wrap.setAttribute("tabindex", "-1");
  mount.wrap.focus({ preventScroll: true });
}

/**
 * A key for each fold of *folds*, by what it is: its summary text plus its own text, and among folds with an identical
 * pair, their order (first identical, second identical). A fold inserted or removed elsewhere moves no key.
 */
function foldKeys(folds: HTMLDetailsElement[]): string[] {
  const seen = new Map<string, number>();
  return folds.map((fold) => {
    const base = `${fold.querySelector(":scope > summary")?.textContent ?? ""}\u0000${fold.textContent ?? ""}`;
    const nth = seen.get(base) ?? 0;
    seen.set(base, nth + 1);
    return `${nth}|${base}`;
  });
}

/** The open folds in *box*, by summary text, own text and order among identical folds. */
function openFolds(box: HTMLElement): Set<string> {
  const folds = [...box.querySelectorAll<HTMLDetailsElement>(".ir-body details")];
  const keys = foldKeys(folds);
  return new Set(keys.filter((_, index) => folds[index].open));
}

/** Open again the folds of a rebuilt body that were open before, matched by what they are. */
function reopenFolds(body: HTMLElement, open: Set<string>): void {
  if (!open.size) return;
  const folds = [...body.querySelectorAll<HTMLDetailsElement>("details")];
  foldKeys(folds).forEach((key, index) => {
    if (open.has(key)) folds[index].open = true;
  });
}

function fitLater(mount: Mount): void {
  const run = () => (mount.main.querySelector<HTMLElement & { fit?: () => void }>(".ir-body")?.fit?.());
  if (typeof requestAnimationFrame === "function") requestAnimationFrame(run);
}

/** Measure the clamp again when the reader's width changes, as wrapping follows a dragged window. */
function watchWidth(mount: Mount): void {
  if (typeof ResizeObserver !== "function") return;
  mount.watch = new ResizeObserver((entries) => {
    const width = Math.round(entries[entries.length - 1]?.contentRect.width ?? 0);
    if (!width || width === mount.width) return;
    mount.width = width;
    fitLater(mount);
  });
  mount.watch.observe(mount.wrap);
}

function repliesBox(mount: Mount, data: IssueRead): HTMLElement {
  const box = el("div", { class: "ir-box" }, el("h4", {}, data.replies_total ? `Replies (${data.replies_total})` : "Replies"));
  if (!data.replies_total) {
    box.append(el("p", { class: "ir-dim" }, mount.community ? "None yet. Yours would be the first." : "None."));
    return box;
  }
  if (data.replies_total > data.replies.length) {
    box.append(el("p", { class: "ir-dim ir-note" }, `The last ${data.replies.length} of ${data.replies_total}.`));
  }
  for (const reply of data.replies) {
    box.append(
      el(
        "div",
        { class: "ir-reply" },
        el("p", { class: "ir-reply-by" }, el("b", {}, reply.author.login), ` ${ageWords(reply.created_at)}`),
        el("p", { class: "ir-reply-text" }, reply.body + (reply.cut ? " ..." : "")),
      ),
    );
  }
  return box;
}

function pictureBox(mount: Mount, data: IssueRead, count: number, issueUrl: string): HTMLElement {
  const box = el("div", { class: "ir-box ir-pics" }, el("h4", {}, photoIcon(), `${count === 1 ? "Picture" : "Pictures"} in the issue (${count})`));
  const first = data.pictures[0];
  if (first) {
    const holder = el("div", { class: "ir-thumb-wait" }, el("span", { class: "sr-only" }, "Loading the picture."));
    const thumb = el(
      "button",
      { type: "button", class: "ir-thumb", title: "Show this picture larger, here", "aria-label": `Show the picture larger: ${first.alt || "picture 1"}` },
      holder,
    );
    if (data.pictures.length > 1) thumb.append(el("span", { class: "ir-count" }, `+${data.pictures.length - 1}`));
    thumb.addEventListener("click", () => showBig(mount, data, 0, issueUrl));
    box.append(thumb);
    void pictureInto(mount, data, first.n, holder, issueUrl);
  }
  if (data.pictures_more > 0) {
    box.append(el("p", { class: "ir-dim ir-note" }, openButton(mount, issueUrl, `${data.pictures_more} more on GitHub`)));
  }
  return box;
}

/** Revoke the large picture's URL (never a thumbnail's: each has its own). */
function dropBig(mount: Mount): void {
  if (!mount.bigUrl) return;
  URL.revokeObjectURL?.(mount.bigUrl);
  mount.urls = mount.urls.filter((url) => url !== mount.bigUrl);
  mount.bigUrl = null;
}

function hideBig(mount: Mount): void {
  dropBig(mount);
  mount.shown = null;
  mount.big.hidden = true;
  mount.big.replaceChildren();
}

function showBig(mount: Mount, data: IssueRead, index: number, issueUrl: string, focus = true): void {
  const pic = data.pictures[index];
  if (!pic) return hideBig(mount);
  dropBig(mount);
  mount.shown = index;
  const frame = el("div", { class: "ir-big-pic" }, el("span", { class: "sr-only" }, "Loading the picture."));
  const close = el("button", { type: "button", class: "btn btn-quiet ir-big-close", title: "Close the large picture" }, closeIcon(), el("span", {}, "Close picture"));
  close.addEventListener("click", () => hideBig(mount));
  const head = el(
    "div",
    { class: "ir-big-head" },
    el("span", { class: "ir-dim" }, data.pictures.length > 1 ? `Picture ${index + 1} of ${data.pictures.length}` : "Picture in the issue"),
  );
  if (data.pictures.length > 1) {
    const step = (to: number, label: string) => {
      const node = el("button", { type: "button", class: "btn btn-quiet", title: `${label} picture`, disabled: to < 0 || to >= data.pictures.length }, label);
      node.addEventListener("click", () => showBig(mount, data, to, issueUrl));
      return node;
    };
    head.append(step(index - 1, "Previous"), step(index + 1, "Next"));
  }
  head.append(close);
  mount.big.replaceChildren(head, frame);
  mount.big.hidden = false;
  void pictureInto(mount, data, pic.n, frame, issueUrl, true);
  if (focus) close.focus({ preventScroll: true });
}

/** Load picture *n* and put it into *holder*; a failure says so with Open on GitHub. */
async function pictureInto(mount: Mount, data: IssueRead, n: number, holder: HTMLElement, issueUrl: string, large = false): Promise<void> {
  const alt = data.pictures.find((pic) => pic.n === n)?.alt ?? "";
  const build = mount.build;
  // Still the reader shown, the same build, and the holder still inside it: a reopened row has a new reader under the
  // same key, and a closed large picture has left the reader. Nothing else may be given a URL nobody revokes.
  const wanted = (): boolean => mounts.get(mount.key) === mount && mount.build === build && mount.wrap.contains(holder);
  try {
    const blob = await pictureOf(mount.context, mount.id, n, data.updated_at);
    if (!wanted()) return;
    if (typeof URL.createObjectURL !== "function") throw new Error("This browser cannot show the picture.");
    const url = URL.createObjectURL(blob);
    mount.urls.push(url);
    if (large) mount.bigUrl = url;
    const img = el("img", { class: large ? "ir-img-big" : "ir-img", alt: alt || "A picture in the issue", src: url });
    holder.replaceChildren(img);
    holder.classList.remove("ir-thumb-wait");
  } catch {
    if (!wanted()) return;
    const fail = el("p", { class: "ir-picfail" }, "Picture not shown. ", openButton(mount, issueUrl), ".");
    // A failed thumbnail is no button to enlarge.
    const thumb = holder.closest(".ir-thumb");
    if (thumb) thumb.replaceWith(fail);
    else holder.replaceChildren(fail);
  }
}

function decode(b64: string): Uint8Array {
  const binary = atob(b64);
  const bytes = new Uint8Array(binary.length);
  for (let i = 0; i < binary.length; i += 1) bytes[i] = binary.charCodeAt(i);
  return bytes;
}

/** The issue edit time whose pictures the caches hold, per item. */
const pictureVersions = new Map<string, string>();

/** A newer answer arrived: drop the item's pictures kept for an older one (a URL already shown keeps its own blob). */
function forgetOlderPictures(id: string, version: string): void {
  const before = pictureVersions.get(id);
  pictureVersions.set(id, version);
  if (before === undefined || before === version) return;
  for (const map of [blobs, blobLoads] as Array<Map<string, unknown>>) {
    for (const key of [...map.keys()]) {
      if (key.startsWith(`${id}#`) && !key.endsWith(`@${version}`)) map.delete(key);
    }
  }
}

/**
 * Picture *n* of item *id* as a blob, read in parts through the bridge (the frame cannot fetch). *version* is the
 * issue's edit time: a picture replaced on GitHub is read again under the newer answer.
 */
export function pictureOf(context: ExtensionContext, id: string, n: number, version = ""): Promise<Blob> {
  const key = `${id}#${n}@${version}`;
  const held = blobs.get(key);
  if (held) return Promise.resolve(held);
  const loading = blobLoads.get(key);
  if (loading) return loading;
  const task = (async () => {
    const first = await fetchIssuePicture(context, id, n, 0);
    if (!PICTURE_TYPES.has(first.type)) throw new Error(`not a jpeg or png (${first.type})`);
    const parts = Math.max(1, Math.min(first.parts, 200));
    const pieces: Uint8Array[] = new Array<Uint8Array>(parts);
    pieces[0] = decode(first.data);
    const rest = Array.from({ length: parts - 1 }, (_, i) => i + 1);
    const worker = async (): Promise<void> => {
      for (let part = rest.shift(); part !== undefined; part = rest.shift()) {
        pieces[part] = decode((await fetchIssuePicture(context, id, n, part)).data);
      }
    };
    await Promise.all(Array.from({ length: Math.min(PARALLEL, rest.length) }, worker));
    const blob = new Blob(pieces as BlobPart[], { type: first.type });
    // An answer for a newer edit arrived while this loaded: keep nothing for the older one.
    const current = pictureVersions.get(id);
    if (current === undefined || current === version) blobs.set(key, blob);
    while (blobs.size > BLOBS_MAX) blobs.delete(blobs.keys().next().value as string);
    return blob;
  })();
  blobLoads.set(key, task);
  return task.finally(() => {
    if (blobLoads.get(key) === task) blobLoads.delete(key);
  });
}

// ── Take it on ─────────────────────────────────────────────────────────────

const TAKE_UNCONFIRMED = "Take it on is not confirmed. Look in the Parking Lot before you press again.";
const taken = new Map<string, TakeOnResult>();
const taking = new Set<string>();
const slotOpeners = new WeakMap<HTMLElement, () => void>();

/** True while a Take it on for item *id* is in flight (a rebuilt button is drawn busy). */
export const isTaking = (id: string): boolean => taking.has(id);

/** The Take it on answer for item *id* while its row is open. */
export const takenOf = (id: string): TakeOnResult | null => taken.get(id) ?? null;

function busy(id: string, on: boolean): void {
  for (const node of document.querySelectorAll<HTMLButtonElement>("button[data-focus]")) {
    if (node.dataset.focus !== `${id}:take` && node.dataset.focus !== `u:${id}:take`) continue;
    node.disabled = on;
    node.toggleAttribute("aria-busy", on);
    if (on) node.setAttribute("aria-busy", "true");
  }
}

/**
 * File the community request *id* in the Parking Lot. One request at a time per item, however often the button is
 * clicked; the answer shows in the row's result line, an error through *onError*. A lost answer is waited out by asking again, which the
 * server answers with the task it already filed (2026-12-23).
 */
export async function takeOn(
  context: ExtensionContext,
  id: string,
  onError: (message: string, kind: "info" | "error") => void,
  alive: () => boolean = () => true,
): Promise<void> {
  if (taking.has(id)) return;
  taking.add(id);
  busy(id, true);
  try {
    let result: TakeOnResult | null = null;
    let refusal: unknown = null;
    let late = false;
    // Any answer the server wrote says what it filed, a 503 included.
    const wrote = (error: unknown): boolean => error instanceof AeRequestError && error.status !== 408 && error.code !== "http_error";
    const got = await confirmStart({
      ids: [`take:${id}`],
      post: () => takeOnIssue(context, id),
      check: async () => {
        try {
          result = await takeOnIssue(context, id);
        } catch (error) {
          if (!wrote(error)) throw error;
          refusal = error;
        }
        return true;
      },
      waiting: () => {
        late = true;
        onError(STILL_STARTING, "info");
      },
      alive,
      refused: wrote,
    });
    if (refusal) throw refusal;
    if (late) onError("", "info");
    result = got ? got.made : result!;
    taken.set(id, result);
    for (const slot of document.querySelectorAll<HTMLElement>("[data-ir-result]")) {
      if (slot.dataset.irResult === id) paintResult(slot, id);
    }
  } catch (error) {
    if (error instanceof StartAbandoned) return;
    onError(error instanceof StartUnconfirmed ? TAKE_UNCONFIRMED : describeError(error), "error");
  } finally {
    taking.delete(id);
    busy(id, false);
  }
}

function paintResult(slot: HTMLElement, id: string): void {
  const result = taken.get(id);
  // The slot stays in the page while empty (style.css hides an empty one without display: none), so a screen
  // reader hears the line when it fills.
  if (!result) {
    slot.replaceChildren();
    return;
  }
  const open = el(
    "button",
    { type: "button", class: "btn btn-quiet ir-lot", title: "Open the Session Dashboard, where the Parking Lot is" },
    "Open the Parking Lot",
  );
  open.addEventListener("click", () => slotOpeners.get(slot)?.());
  const words =
    result.outcome === "filed"
      ? el("p", {}, el("b", {}, "Parked: "), `${result.title} is in the Parking Lot, with this issue linked. No slot taken.`)
      : el("p", {}, el("b", {}, "Already in the Parking Lot: "), `${result.title}.`);
  const warnings = (result.warnings ?? []).map((text) => el("p", { class: "ir-warn" }, text));
  slot.replaceChildren(el("div", { class: "ir-result-text" }, words, ...warnings), open);
}

/** The result line under a community row's toolbar, filled while a Take it on answer is held for it. */
export function resultSlot(id: string, openLot: () => void): HTMLElement {
  const slot = el("div", { class: "ir-result", role: "status", "aria-live": "polite", "data-ir-result": id });
  slotOpeners.set(slot, openLot);
  paintResult(slot, id);
  return slot;
}

