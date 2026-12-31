// The pane beside the repo list (2026-12-22): one open repo with everything open in it, or, before
// one is picked, what is in motion (nothing to do yet) and what is quiet. It draws from gitStore.ts
// and mounts alone in any host. A pull request or an alert of an open repo opens below its row, with what can be done
// about it (repoRows.ts, 2026-12-23); every other row opens GitHub, as it always did.
//
// Back is named for where it leads, by the host's own width (repos.css, container queries); the list
// puts the page back where it was (repoList.ts).

import type { ExtensionContext } from "@omnigent/extension-sdk";
import { Box, ClipboardList, createElement } from "lucide";
import type { AttentionItem, AttentionSource, GitAlert } from "./api";
import { getAttention, showInNeedsYou, SOURCE_NAMES } from "./attentionStore";
import { el, replaceChildren } from "./dom";
import {
  ageText,
  ago,
  analyze,
  checksText,
  counted,
  dependabotUrl,
  getGit,
  hasRow,
  isOldBranch,
  fixedSince,
  OLD_BRANCH_DAYS,
  onGit,
  pickedRow,
  pickRepo,
  plural,
  pullFacts,
  pullPill,
  type RepoRow,
  repoRows,
  setGitChip,
  shortName,
  type Tone,
  whenShort,
} from "./gitStore";
import { alertTriangleIcon, chevronLeftIcon, chevronRightIcon, externalLinkIcon, gitBranchIcon, issueIcon, pullIcon } from "./icons";
import { sinceText } from "./needsModel";
import { createRepoRows, fixedBy, itemFor, pullItem, pullKey, type Thing, worstOf } from "./repoRows";
import { focusOn, ghLink, keepingFocus, mineTag, readError, scrollerOf, type ShipHooks } from "./repoList";
import { OPEN_LABEL, openOrShow } from "./openLink";

type Glyph = "pull" | "alert" | "issue" | "branch" | "report" | "view";

function glyph(kind: Glyph): SVGElement {
  if (kind === "pull") return pullIcon(false);
  if (kind === "alert") return alertTriangleIcon();
  if (kind === "issue") return issueIcon(17);
  if (kind === "branch") return gitBranchIcon(17);
  return createElement(kind === "report" ? ClipboardList : Box, { class: "icon", width: 17, height: 17, "aria-hidden": "true" });
}

interface Line {
  glyph: Glyph;
  title: string;
  word: string;
  tone: Tone;
  /** More facts about the row: its tooltip. */
  hint?: string;
  /** The grey facts: the first to go when the row gets narrow, a line of their own on a phone (repos.css). */
  note?: string[];
  url?: string;
  /** Tells apart two rows with the same words and link. */
  bucket?: string;
  /** An alert's severity, in one word. */
  severity?: string;
  /** What a row that stays on the page does instead of opening GitHub. */
  go?: () => void;
  /** The pull request or alerts a row opens below itself. */
  thing?: Thing;
}

const lineKey = ({ url, title, bucket }: Line): string => `line:${url ?? ""}:${bucket ?? ""}:${title}`;

const faceOf = (line: Line) => ({ icon: () => glyph(line.glyph), title: line.title, word: line.word, tone: line.tone, note: line.note ?? [], severity: line.severity });

/** The facts for a phone's one line: `web · checks passed · 2 days ago`. */
const brief = (facts: string[]): string => facts.map((fact) => fact.replace(/^(updated|last commit) /, "")).join(" · ");

const age = (iso: string | null | undefined, now: number): string => {
  const at = iso ? Date.parse(iso) : Number.NaN;
  return Number.isNaN(at) ? "" : sinceText(at, now);
};

function alertLines({ repo }: RepoRow, now: number): Line[] {
  // One line per package and bucket: 22 alerts of one package are one line, not 22.
  const groups = new Map<string, GitAlert[]>();
  for (const alert of repo.alerts) {
    const key = `${alert.bucket}:${alert.package}`;
    groups.set(key, [...(groups.get(key) ?? []), alert]);
  }
  return [...groups.values()].map((alerts) => {
    const first = alerts[0]!;
    const waiting = first.bucket === "waiting";
    const since = ageText(fixedSince(alerts), now);
    const by = fixedBy(alerts);
    const note = waiting
      ? [by ? `fixed by #${by}` : `fixed on ${repo.default_branch}${since ? ` ${since === "today" ? since : `${since} ago`}` : ""}`]
      : [`${first.installed.length ? first.installed.join(", ") : "version not found"} installed`, ...(first.patched ? [`fixed in ${first.patched}`] : [])];
    const url = alerts.length === 1 ? first.url : dependabotUrl(repo.repo);
    return {
      glyph: "alert",
      thing: { kind: "alert", key: `alert:${first.bucket}:${first.package}`, repo, url, alerts, item: waiting ? null : itemFor(repo) },
      title: `${plural(alerts.length, "alert")}, ${first.package}`,
      word: waiting ? "Waiting on GitHub" : "To fix",
      tone: waiting ? "muted" : "err",
      note,
      severity: worstOf(alerts),
      hint: note.join(", "),
      bucket: first.bucket,
      url,
    };
  });
}

function branchLines({ repo }: RepoRow, now: number): Line[] {
  return [...repo.branches]
    .sort((a, b) => Number(a.kept ?? false) - Number(b.kept ?? false))
    .map((branch) => {
      const old = isOldBranch(branch, now);
      const since = old ? ageText(branch.last_commit_at, now) : age(branch.last_commit_at, now);
      const last = ago(branch.last_commit_at, now);
      return {
        glyph: "branch",
        title: branch.name,
        word: branch.kept ? "Kept" : [old ? "Old" : "Recent", since].filter(Boolean).join(", "),
        tone: old ? "warn" : "muted",
        // The word beside it says the age, unless the branch is kept.
        note: [branch.ahead ? plural(branch.ahead, "commit") : "", branch.kept && last ? `last commit ${last}` : ""].filter(Boolean),
        hint: [branch.name, branch.ahead ? `${plural(branch.ahead, "commit")}, no pull request` : "no pull request", last ? `last commit ${last}` : ""]
          .filter(Boolean)
          .join(", "),
        url: branch.url,
      };
    });
}

const itemLine = (kind: Glyph, item: AttentionItem, word: string, tone: Tone): Line => ({
  glyph: kind,
  title: item.title,
  word,
  tone,
  hint: item.meta,
  url: item.url,
});

const seenAt = (item: AttentionItem): number => Date.parse(item.first_seen ?? "") || 0;
const newestFirst = (a: AttentionItem, b: AttentionItem): number => seenAt(b) - seenAt(a);

/** The sections of an opened repo, each only when it has rows. */
function sections(row: RepoRow, now: number): Array<[string, Line[]]> {
  const { repo, items, reports } = row;
  const issues = items.filter((item) => item.source === "issues" || item.source === "community");
  // Every other waiting item whose row the answer does not hold (cut to fit, or about no row at all).
  const missing = items.filter((item) => !issues.includes(item) && !hasRow(repo, item));
  const lines = (kind: Glyph, found: AttentionItem[]) =>
    found.map((item) => (item.tone === "urgent" ? itemLine(kind, item, "Urgent", "err") : itemLine(kind, item, "To review", "warn")));
  const lost = (starts: string) => missing.filter((item) => item.kind.startsWith(starts));
  const all: Array<[string, Line[]]> = [
    [
      "Pull requests",
      [
        ...repo.prs.map((pr): Line => {
          const pill = pullPill(pr);
          const facts = pullFacts(pr, now);
          // "Checks failing" is not said twice.
          const note = pill.label.toLowerCase() === checksText(pr.checks) ? facts.slice(1) : facts;
          const thing: Thing = { kind: "pull", key: pullKey(pr.url), repo, url: pr.url, number: pr.number, pr, ...pullItem(repo, pr.url) };
          if (thing.snoozed) note.push(thing.snoozed.replace(/^S/, "s"));
          // Not green once the newest read failed: the word says when it was true.
          const { error, at } = getGit();
          const old = error && pill.tone === "ok";
          const word = old && at ? `${pill.label} at ${whenShort(new Date(at).toISOString(), now)}` : pill.label;
          return { glyph: "pull", title: `#${pr.number} ${pr.title}`, word, tone: old ? "muted" : pill.tone, note, hint: facts.join(", "), url: pr.url, thing };
        }),
        ...lost("pr-").map((item): Line => {
          const [line] = lines("pull", [item]);
          const number = Number(/\/pull\/(\d+)$/.exec(item.url)?.[1]);
          return number ? { ...line!, thing: { kind: "pull", key: pullKey(item.url), repo, url: item.url, number, pr: null, snoozed: null, item: itemFor(repo, item.url) } } : line!;
        }),
      ],
    ],
    ["Alerts", [...alertLines(row, now), ...lines("alert", lost("alerts-"))]],
    ["Issues", lines("issue", issues)],
    ["Branches", [...branchLines(row, now), ...lines("branch", lost("branch"))]],
    ["Other", lines("alert", missing.filter((item) => !/^(pr-|alerts-|branch)/.test(item.kind)))],
    ["Reports", [...reports].sort(newestFirst).map((item) => itemLine("report", item, age(item.first_seen, now), "muted"))],
  ];
  return all.filter(([, rows]) => rows.length > 0);
}

/** Quiet links to the rows Needs you holds about this repo, one per source: the panel shows just those rows. */
function needsYou(items: AttentionItem[], repo: string): HTMLElement | null {
  const sources = new Map<AttentionSource, number>();
  for (const { source } of items) sources.set(source, (sources.get(source) ?? 0) + 1);
  if (!sources.size) return null;
  // A long Needs you answer drops rows from its tail, so the count may be low.
  const plus = getAttention().data?.more ? "+" : "";
  const links = [...sources].map(([source, n]) => {
    const name = SOURCE_NAMES[source];
    const node = el(
      "button",
      { type: "button", class: "linkish needs-link-btn", title: `Open the Needs you panel, showing only ${name}`, "data-focus": `needs:${source}` },
      sources.size === 1 ? `${n}${plus} in Needs you` : `${n}${plus} ${name}`,
    );
    node.addEventListener("click", () => showInNeedsYou(source, repo));
    return node;
  });
  return el("span", { class: "gr-needs" }, ...(sources.size === 1 ? links : ["In Needs you:", ...links]));
}

/** Put the pane in *host*; the answer takes it out again. */
export function mountRepoPane(context: ExtensionContext, host: HTMLElement, ship?: ShipHooks): () => void {
  const body = el("div", { class: "gr-pane-body" });
  const root = el("section", { class: "gr-card gr-pane", "aria-label": "Repo" }, body);

  /** The row whose press is running, so a repo it opens knows where Back returns to. */
  let going: string | null = null;

  const rows = createRepoRows(context, root, (force) => draw(force));

  function lineRow(line: Line): HTMLElement {
    if (line.thing) return rows.node(line.thing.key);
    const inner = [
      glyph(line.glyph),
      el(
        "span",
        { class: "gr-text" },
        // A branch's end is what tells it from the next one, so a phone shows all of it.
        el("span", { class: line.glyph === "branch" ? "gr-title gr-whole" : "gr-title" }, line.title),
        // Two wordings, one shown by the host's width.
        ...(line.note?.length ? [el("span", { class: "gr-note" }, line.note.join(", ")), el("span", { class: "gr-brief" }, brief(line.note))] : []),
      ),
      el("span", { class: `gr-state gr-${line.tone}` }, line.word),
      line.url || line.go ? chevronRightIcon(15) : null,
    ].filter((node): node is HTMLElement | SVGElement => node !== null);
    const attrs = { class: "gr-line", title: line.hint || line.title, "data-focus": lineKey(line) };
    if (line.go) {
      const node = el("button", { type: "button", ...attrs }, ...inner);
      node.addEventListener("click", () => {
        going = lineKey(line);
        line.go!();
        going = null;
      });
      return el("li", {}, node);
    }
    return el("li", {}, ghLink(context, root, line.url ?? "", attrs, ...inner));
  }
  const cutNote = () => el("p", { class: "meta" }, "Lists shortened to fit: GitHub may hold more.");
  const list = (label: string, lines: Line[]) =>
    el("ul", { class: `gr-lines${lines.some((line) => line.thing) ? " rr-list" : ""}`, "aria-label": label }, ...lines.map(lineRow));

  function drawRepo(row: RepoRow, found: Array<[string, Line[]]>): void {
    const { repo } = row;
    // Beside the list it leads to In motion; standing in for the list, to the list. repos.css shows one
    // of the two by the host's width, so the name is right through a live resize.
    const back = [["alone", "Back to the repos"] as const, ["beside", ship ? "Back to Needs you" : "Back to In motion"] as const].map(([where, words]) => {
      const node = el("button", { type: "button", class: `gr-back gr-back-${where}`, title: words, "aria-label": words, "data-focus": `back-${where}` }, chevronLeftIcon(18));
      node.addEventListener("click", () => pickRepo(null));
      return node;
    });
    const open = el("button", { type: "button", class: "btn gr-open", "data-focus": "open" }, externalLinkIcon(), OPEN_LABEL);
    open.addEventListener("click", () => void openOrShow(context, repo.url, root));
    const { data, error } = getGit();
    const failed = readError(error);
    // Said here only where the list, which says it too, is hidden.
    failed?.classList.add("gr-pane-status");
    replaceChildren(body, [
      failed,
      el(
        "div",
        { class: "gr-pane-head" },
        ...back,
        el("h3", { class: "gr-h", title: repo.repo }, shortName(repo.repo)),
        mineTag(row),
        repo.view_only ? el("span", { class: "gr-tag", title: "Listed to look at; left out of the counts" }, "View only") : null,
        needsYou(row.items, row.repo.repo),
        open,
      ),
      repo.error ? el("p", { class: "gr-err gr-error" }, repo.error) : null,
      ...found.flatMap(([label, lines]) => [rows.heading(label) ?? el("h4", { class: "gr-lab" }, label), rows.gone(label), lines.length ? list(label, lines) : null]),
      data?.list_cut ? cutNote() : found.length || repo.error ? null : el("p", { class: "meta" }, "Nothing open."),
    ]);
  }

  function drawHome(all: RepoRow[], now: number): void {
    const data = getGit().data!;
    const cut = data.list_cut;
    const { oldBranches, recentBranches, keptBranches, motion } = analyze(data, now);
    const branches = () => setGitChip("branches", true);
    const quiet: Line[] = [
      ...(oldBranches
        ? [{ glyph: "branch" as const, title: `${counted(oldBranches, cut, "old branch", "old branches")} with no pull request`, word: `Over ${OLD_BRANCH_DAYS} days`, tone: "warn" as const, go: branches }]
        : []),
      ...(recentBranches
        ? [{ glyph: "branch" as const, title: `${counted(recentBranches, cut, "recent branch", "recent branches")} with no pull request`, word: `Under ${OLD_BRANCH_DAYS} days`, tone: "muted" as const, go: branches }]
        : []),
      ...(keptBranches
        ? [{ glyph: "branch" as const, title: `${plural(keptBranches, "branch", "branches")} kept on purpose`, word: "Kept", tone: "muted" as const, go: branches }]
        : []),
      ...all
        .filter(({ repo }) => repo.view_only)
        .map(({ repo }) => {
          const open = [
            repo.prs.length ? counted(repo.prs.length, cut, "pull request") : "",
            repo.alerts.length ? counted(repo.alerts.length, cut, "alert") : "",
          ].filter(Boolean);
          // An empty list in a cut answer may be a list that was cut.
          const words = open.length ? ` ${open.join(", ")}` : cut ? ", lists shortened" : " with nothing open";
          return {
            glyph: "view" as const,
            title: `${shortName(repo.repo)}${words}`,
            word: "View only",
            tone: "muted" as const,
            go: () => pickRepo(repo.repo),
          };
        }),
    ];
    replaceChildren(body, [
      el("div", { class: "gr-pane-head" }, el("h3", { class: "gr-h" }, "In motion"), el("span", { class: "gr-sub" }, "nothing to do yet")),
      motion.length
        ? list("In motion", motion.map((row) => ({ ...row, glyph: row.icon })))
        : el("p", { class: "meta" }, "No drafts, no checks running."),
      quiet.length ? el("h4", { class: "gr-lab" }, "Quiet") : null,
      quiet.length ? list("Quiet", quiet) : null,
      cut ? cutNote() : null,
    ]);
  }

  let opened: string | null = null;
  /** What the open repo last drew: the same again is not drawn, so a poll moves nothing. */
  let drawn = "";

  function draw(force = false): void {
    // No list to stand beside before the first answer, or where Git is not set up.
    root.hidden = !getGit().data?.configured;
    if (root.hidden) {
      // The same answer may come back: it is drawn again then, with nothing open and nothing asked.
      rows.leave();
      opened = null;
      drawn = "";
      return replaceChildren(body, []);
    }
    const now = Date.now();
    const all = repoRows();
    const row = pickedRow(all);
    root.setAttribute("aria-label", row ? row.repo.repo : "In motion");
    const name = row?.repo.repo ?? null;
    if (name !== opened) rows.leave();
    opened = name;
    if (!row) {
      drawn = "";
      return keepingFocus(root, () => drawHome(all, now));
    }
    const found = sections(row, now);
    rows.begin(found.flatMap(([section, lines]) => lines.flatMap((line) => (line.thing ? [{ section, thing: line.thing, face: faceOf(line) }] : []))), force);
    // The line that says why a row left keeps its place when it was the last one there.
    const from = rows.goneFrom();
    if (from && !found.some(([label]) => label === from)) found.splice(from === "Alerts" && found[0]?.[0] === "Pull requests" ? 1 : 0, 0, [from, []]);
    const next = JSON.stringify([row, found, getGit().data?.list_cut, getAttention().data?.more, rows.signature()]);
    if (!force && next === drawn) return;
    drawn = next;
    // The row under the finger stays there: a draw empties the pane for a moment, and a page cut short by that has
    // already moved, and a row that closes above it takes its height along.
    const mark = rows.mark();
    const top = mark?.()?.getBoundingClientRect().top;
    keepingFocus(root, () => drawRepo(row, found));
    rows.end();
    const after = mark?.()?.getBoundingClientRect().top;
    if (top !== undefined && after !== undefined && after !== top) scrollerOf(root).scrollTop += after - top;
  }

  let { picked } = getGit();
  /** The row of this pane that opened the repo; null when the list did. */
  let opener: string | null = null;
  const changed = (): void => {
    const next = getGit().picked;
    const opened = next !== null && next !== picked;
    const closed = next === null && picked !== null;
    const active = document.activeElement;
    // A poll can close a repo too: then the focus moves only if it was in here.
    const held = !active || active === document.body || root.contains(active);
    if (opened) opener = going;
    const leaving = ship?.leaving();
    picked = next;
    draw();
    if (!opened && !closed) return;
    // After every piece has drawn: in a narrow host the list is gone now, so the focus moves here.
    // The list has already taken the page and the focus back when a repo closes.
    queueMicrotask(() => {
      if (closed) {
        if (held && opener && !leaving) focusOn(root, opener);
        return;
      }
      const back = body.querySelector<HTMLElement>(".gr-back-alone");
      const shown = back?.getClientRects().length ? back : body.querySelector<HTMLElement>(".gr-back-beside");
      // On a wide host a repo opened from the list leaves the focus on its row there.
      if (shown !== back && !opener) return;
      shown?.focus({ preventScroll: true });
      if (shown === back && root.getBoundingClientRect().top < 0) root.scrollIntoView?.({ block: "start" });
    });
  };
  host.append(root);
  draw();
  const stop = onGit(changed);
  return () => {
    stop();
    rows.stop();
    root.remove();
  };
}
