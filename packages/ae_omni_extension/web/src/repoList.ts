// The repo list (2026-12-22): Company, Mine, All; search; one filter menu; each repo with one status
// word, worst first; the quiet ones folded; the last sweep, the accounts read and the gear. It draws
// from gitStore.ts and mounts alone in any host (git.ts puts it beside repoPane.ts). Picking a repo
// is all it tells the pane.
//
// The head, the search box and the menu are built once and only the rows are drawn again, so a poll
// never closes the menu, drops the caret or moves the list.

import type { ExtensionContext } from "@omnigent/extension-sdk";
import { describeError, type GitAccount, type GitOverview, type GitScope } from "./api";
import { getAttention, showInNeedsYou } from "./attentionStore";
import { CARD_SETTINGS_EVENT } from "./board";
import { el, notice, replaceChildren } from "./dom";
import {
  FILTERS,
  getGit,
  matches,
  onGit,
  pickedRow,
  pickRepo,
  plural,
  publishGit,
  type RepoRow,
  repoRows,
  runTone,
  runWords,
  setGitChip,
  setGitScope,
  shortName,
  whenShort,
} from "./gitStore";
import { checkIcon, chevronDownIcon, chevronRightIcon, searchIcon, settingsIcon } from "./icons";
import { openOrShow } from "./openLink";
import { attachPopover } from "./socialMenu";

const SCOPES: Array<{ id: GitScope; label: string; title: string }> = [
  { id: "company", label: "Company", title: "The company's repos, read with the company's tokens" },
  { id: "mine", label: "Mine", title: "Your own repos, read with your own GitHub tokens" },
  { id: "all", label: "All", title: "Both lists; a repo in both shows once, under Company" },
];

export const isScope = (value: unknown): value is GitScope => SCOPES.some((scope) => scope.id === value);

/** A link to GitHub that opens through the host and falls back to showing the URL in *root*. */
export function ghLink(
  context: ExtensionContext,
  root: HTMLElement,
  url: string,
  attrs: Record<string, string>,
  ...children: Array<Node | string>
): HTMLElement {
  if (!url.startsWith("https://github.com/")) return el("span", attrs, ...children);
  const link = el("a", { ...attrs, href: url, target: "_blank", rel: "noopener noreferrer" }, ...children);
  link.addEventListener("click", (event) => {
    event.preventDefault();
    void openOrShow(context, url, root);
  });
  return link;
}

/** Draw *root* again and give the focus back to the control that had it (its `data-focus`). */
export function keepingFocus(root: HTMLElement, draw: () => void): void {
  const key = root.contains(document.activeElement) ? (document.activeElement as HTMLElement).dataset.focus : undefined;
  draw();
  if (key && !root.contains(document.activeElement)) focusOn(root, key);
}

/** Focus the control of *root* with this `data-focus`; false when it is not there. */
export function focusOn(root: HTMLElement, key: string): boolean {
  const node = [...root.querySelectorAll<HTMLElement>("[data-focus]")].find((found) => found.dataset.focus === key);
  node?.focus({ preventScroll: true });
  return node !== undefined;
}

/** A failed read, in words: said above the list, and in an open repo that stands in for it. */
export const readError = (error: unknown): HTMLElement | null =>
  error ? notice(`The Git repos could not be read (${describeError(error)}).`, "error") : null;

/** The nearest thing that scrolls *node*. */
export function scrollerOf(node: HTMLElement): Element {
  for (let at = node.parentElement; at; at = at.parentElement) {
    if (at.scrollHeight > at.clientHeight && /auto|scroll/.test(getComputedStyle(at).overflowY)) return at;
  }
  return document.scrollingElement ?? document.documentElement;
}

/** The "Mine" tag of a repo from the viewer's own list. */
export const mineTag = ({ repo }: RepoRow): HTMLElement | null =>
  repo.scope === "mine" ? el("span", { class: "gr-tag", title: "From your own list" }, "Mine") : null;

function repoButton(row: RepoRow, picked: boolean): HTMLElement {
  const { repo, state } = row;
  const node = el(
    "button",
    {
      type: "button",
      class: `gr-repo${picked ? " is-on" : ""}`,
      "aria-pressed": String(picked),
      "data-repo": repo.repo,
      "data-focus": `repo:${repo.repo}`,
      title: picked ? `${repo.repo}: press again to close it` : repo.repo,
    },
    el("span", { class: "gr-name" }, shortName(repo.repo)),
    mineTag(row),
    el("span", { class: `gr-state gr-${state.tone}` }, state.word),
  );
  node.addEventListener("click", () => pickRepo(picked ? null : repo.repo));
  return el("li", {}, node);
}

function sweepLine(data: GitOverview, link: (url: string, cls: string, title: string, text: string) => HTMLElement): Node | null {
  const { sweep } = data;
  if (!sweep) return null;
  if (sweep.error) return el("span", { class: "gr-warn" }, `Dependency Sweep could not be read: ${sweep.error}`);
  const [latest] = sweep.runs;
  if (!latest) return link(sweep.url, "gr-sweep", "Open the Dependency Sweep on GitHub", "The sweep has no runs yet");
  const tone = runTone(latest);
  const ran = `Sweep ran ${whenShort(latest.created_at)}`;
  const full = `${ran}, ${runWords(latest)}`;
  const line = link(latest.url, "gr-sweep", `Dependency Sweep: ${runWords(latest)}`, tone === "ok" ? ran : full);
  line.setAttribute("aria-label", full);
  line.prepend(el("span", { class: `git-dot git-dot-${tone}`, "aria-hidden": "true" }));
  return line;
}

/** An account GitHub refused takes its repos with it, so the list says which, why, and where to act on it. */
function unreadRow(account: GitAccount): HTMLElement {
  const { owner, note } = account;
  const source = account.scope === "mine" || getGit().scope === "mine" ? "git-mine" : "git";
  const listed = getAttention().data?.items.some(
    (item) => item.kind === "account" && item.source === source && item.url.toLowerCase() === `https://github.com/${owner}`.toLowerCase(),
  );
  const go = el(
    "button",
    { type: "button", class: "linkish needs-link-btn", title: `See ${owner} in the Needs you panel`, "data-focus": `account:${source}:${owner}` },
    "See in Needs you",
  );
  go.addEventListener("click", () => showInNeedsYou(source));
  return el(
    "li",
    { class: "gr-unread" },
    el("span", {}, `${owner} could not be read`),
    note ? el("span", { class: "gr-unread-why" }, note) : null,
    listed ? go : null,
  );
}

/** How the pieces stand on the Ship tab (ship/tab.ts, 2026-12-22), where they are no card of their own. */
export interface ShipHooks {
  /** True while the page itself closes the repo to go to another place: then nobody goes back to the list. */
  leaving: () => boolean;
  /** Where the page was when the open repo was opened: that page may hide the list before the list hears of it. */
  openedAt: () => { scroller: Element; top: number };
}

/**
 * Put the list in *host*; the answer takes it out again. With *ship* it is the Ship tab's side list: one menu
 * holds whose repos and which, the search box opens from its icon, and the page has the Settings button.
 */
export function mountRepoList(context: ExtensionContext, host: HTMLElement, ship?: ShipHooks): () => void {
  const scopes = SCOPES.map(({ id, label, title }) => {
    const node = el("button", { type: "button", class: "gr-scope-btn", "data-scope": id, title }, label);
    node.addEventListener("click", () => setGitScope(id));
    return node;
  });

  const search = el("input", {
    type: "search",
    class: "gr-search-input",
    placeholder: "Search",
    "aria-label": "Search repos, pull requests, branches, issues and packages",
    autocomplete: "off",
    spellcheck: "false",
  });
  search.value = getGit().query;
  search.addEventListener("input", () => publishGit({ query: search.value }));

  const filterWord = el("span", { class: "gr-filter-word" });
  const filterCount = el("span", { class: "gr-filter-n" });
  const filterButton = el(
    "button",
    { type: "button", class: "btn gr-filter", "aria-haspopup": "menu", title: "Choose which repos to list" },
    filterWord,
    filterCount,
    chevronDownIcon(14),
  );
  const menu = el("div", { class: "sv-pop gr-menu", role: "menu", "aria-label": "Which repos to list" });
  const options = FILTERS.map((filter) => {
    const count = el("span", { class: "gr-filter-n" });
    const note = el("span", { class: "gr-menu-note" });
    const node = el(
      "button",
      { type: "button", class: "sv-menu-item", role: "menuitemradio", "data-chip": filter.id },
      el("span", { class: "sv-menu-tick" }, checkIcon()),
      el("span", { class: "gr-menu-text" }, filter.label, note),
      count,
    );
    node.addEventListener("click", () => {
      pop.close(true);
      setGitChip(filter.id);
    });
    return { filter, node, count, note };
  });
  // On the Ship tab the menu starts with whose repos.
  const whose = SCOPES.map(({ id, label, title }) => {
    const node = el(
      "button",
      { type: "button", class: "sv-menu-item", role: "menuitemradio", "data-scope": id, title },
      el("span", { class: "sv-menu-tick" }, checkIcon()),
      el("span", { class: "gr-menu-text" }, label),
    );
    node.addEventListener("click", () => {
      pop.close(true);
      setGitScope(id);
    });
    return node;
  });
  const group = (name: string, nodes: HTMLElement[]) =>
    el("div", { role: "group", "aria-label": name }, el("p", { class: "gr-menu-h", "aria-hidden": "true" }, name), ...nodes);
  if (ship) menu.append(group("Whose", whose), group("Show", options.map(({ node }) => node)));
  else menu.append(...options.map(({ node }) => node));
  // The menu closes on a click outside this wrap, so the wrap is there before the menu is attached.
  const menuWrap = el("div", { class: "sv-menu-wrap" }, filterButton, menu);
  const pop = attachPopover(filterButton, menu, () => {
    const { chip, scope } = getGit();
    const chosen = options.find(({ filter }) => filter.id === chip)!.node;
    // Before an answer only whose repos can be chosen.
    (ship && chosen.hidden ? whose.find((node) => node.dataset.scope === scope)! : chosen).focus();
  });
  menu.addEventListener("keydown", (event) => {
    const nodes = [...(ship ? whose.filter((node) => node.isConnected) : []), ...options.map(({ node }) => node).filter((node) => !node.hidden)];
    const at = nodes.indexOf(document.activeElement as HTMLButtonElement);
    const to = { ArrowDown: at + 1, ArrowUp: at - 1, Home: 0, End: nodes.length - 1 }[event.key];
    if (to === undefined) return;
    event.preventDefault();
    nodes[(to + nodes.length) % nodes.length]!.focus();
  });

  const tools = el(
    "div",
    { class: "gr-tools" },
    el("label", { class: "gr-search" }, searchIcon(), search),
    ship ? null : menuWrap,
  );
  /** The Ship tab's search box shows while it holds words, or once its icon opened it. */
  let searchOpen = false;
  const finder = el("button", { type: "button", class: "btn btn-quiet gr-find", "aria-label": "Search repos", title: "Search repos", "aria-expanded": "false" }, searchIcon());
  const closeSearch = () => {
    searchOpen = false;
    publishGit({ query: "" });
  };
  finder.addEventListener("click", () => {
    if (searchOpen || getGit().query) return closeSearch();
    searchOpen = true;
    draw();
    search.focus();
  });
  search.addEventListener("keydown", (event) => {
    if (!ship || event.key !== "Escape") return;
    event.preventDefault();
    closeSearch();
    finder.focus();
  });
  const status = el("div", { class: "gr-status" });
  const rows = el("div", { class: "gr-rows" });
  const foot = el("div", { class: "gr-foot" });
  const root = el(
    "section",
    { class: `${ship ? "gr-side" : "gr-card"} gr-list`, "aria-label": "Repos" },
    el(
      "div",
      { class: "gr-head" },
      el("h3", { class: "gr-h" }, "Repos"),
      ship ? el("div", { class: "gr-side-tools" }, menuWrap, finder) : el("div", { class: "gr-scope", role: "group", "aria-label": "Whose repos to show" }, ...scopes),
    ),
    tools,
    status,
    rows,
    foot,
  );
  const link = (url: string, cls: string, title: string, text: string) => ghLink(context, root, url, { class: cls, title, "data-focus": "sweep" }, text);

  function drawRows(data: GitOverview, all: RepoRow[]): void {
    const { chip, query, quietOpen } = getGit();
    const filter = FILTERS.find((entry) => entry.id === chip)!;
    const picked = pickedRow(all);
    const found = all.filter((row) => matches(row, query));
    const shown = found.filter(filter.has);
    // Under Active the rest fold under one line. A search looks through them too, with nothing to fold.
    const quiet = chip === "active" ? found.filter((row) => !filter.has(row)) : [];
    const searching = query.trim() !== "";
    const open = quietOpen || searching;
    // The Ship tab's stage shows the open repo, so where the search, the filter or the fold leaves its row out, it
    // has one on top.
    const lead = ship && picked && !shown.includes(picked) && !(open && quiet.includes(picked)) ? picked : null;
    const items = shown.map((row) => repoButton(row, row === picked));
    if (quiet.length && searching) items.push(el("li", { class: "gr-quiet-word" }, plural(quiet.length, "quiet repo")));
    else if (quiet.length) {
      const more = el(
        "button",
        { type: "button", class: "gr-repo gr-quiet", "aria-expanded": String(open), "data-focus": "quiet" },
        el("span", { class: "gr-name" }, plural(quiet.length, "quiet repo")),
        open ? chevronDownIcon(15) : chevronRightIcon(15),
      );
      more.addEventListener("click", () => publishGit({ quietOpen: !getGit().quietOpen }));
      items.push(el("li", {}, more));
    }
    if (open) items.push(...quiet.map((row) => repoButton(row, row === picked)));
    const unread = data.accounts.filter((account) => !account.connected).map(unreadRow);
    replaceChildren(rows, [
      lead || items.length ? el("ul", {}, lead ? repoButton(lead, true) : null, ...items) : null,
      items.length ? null : el("p", { class: "meta gr-empty" }, searching ? "No repo matches." : "Nothing here."),
      unread.length ? el("ul", {}, ...unread) : null,
      data.list_cut ? el("p", { class: "meta gr-empty" }, "Lists shortened to fit: a repo may hold more than its word says, and a count with + may be higher.") : null,
    ]);
  }

  function drawFoot(data: GitOverview): void {
    const read = data.accounts.filter((account) => account.connected).length;
    const all = data.accounts.length;
    const gear = el(
      "button",
      { type: "button", class: "admin-gear gr-gear", title: "Card settings", "aria-label": "Settings for Git repos", "data-focus": "gear" },
      settingsIcon(16),
    );
    gear.addEventListener("click", () => gear.dispatchEvent(new CustomEvent(CARD_SETTINGS_EVENT, { bubbles: true, detail: "git" })));
    replaceChildren(foot, [
      // The Ship tab's list has its own Settings.
      el(
        "div",
        { class: "gr-foot-words" },
        sweepLine(data, link),
        el("span", { class: read < all ? "gr-err" : "gr-accounts" }, read < all ? `${read} of ${plural(all, "account")} read` : `${plural(read, "account")} read`),
      ),
      ship ? null : gear,
    ]);
  }

  function draw(): void {
    const { data, error, scope, chip, query } = getGit();
    const ready = Boolean(data?.configured);
    for (const node of scopes) {
      const on = node.dataset.scope === scope;
      node.classList.toggle("is-on", on);
      node.setAttribute("aria-pressed", String(on));
    }
    if (search.value !== query) search.value = query;
    foot.hidden = !ready;
    const finding = searchOpen || query !== "";
    tools.hidden = !ready || (ship !== undefined && !finding);
    finder.hidden = !ready;
    finder.setAttribute("aria-expanded", String(finding));
    for (const node of whose) {
      const on = node.dataset.scope === scope;
      node.classList.toggle("is-on", on);
      node.setAttribute("aria-checked", String(on));
    }
    // Before an answer, and where nothing is set up, only whose repos can be chosen.
    if (ship) {
      const { label } = SCOPES.find(({ id }) => id === scope)!;
      const only = FILTERS.find(({ id }) => id === chip)!;
      filterWord.textContent = chip === "active" ? label : `${label}, ${chip === "all" ? "every repo" : only.label.toLowerCase()}`;
      for (const { node } of options) node.hidden = !ready;
    }
    replaceChildren(status, [
      readError(error),
      // The sweep config failing to read leaves only the extra repos listed.
      ready && data?.error ? el("p", { class: "gr-warn" }, data.error) : null,
    ]);
    if (!data || !ready) {
      const words = data
        ? // The server's setup line is about the company list, so Mine keeps its own words.
          scope === "mine"
          ? "You have no personal repos yet. Add a GitHub account in Cards, under Git."
          : (data.setup ?? "Git repos are not set up on this box.")
        : error
          ? null
          : "Reading...";
      replaceChildren(rows, [words && el("p", { class: `meta gr-empty${data ? " gr-setup" : ""}` }, words)]);
      return;
    }
    const all = repoRows();
    const now = Date.now();
    for (const { filter, node, count, note } of options) {
      const on = filter.id === chip;
      node.classList.toggle("is-on", on);
      node.setAttribute("aria-checked", String(on));
      count.textContent = filter.count(data, all);
      note.textContent = filter.note(data, now);
      if (on && !ship) {
        filterWord.textContent = filter.label;
        filterCount.textContent = count.textContent;
      }
    }
    keepingFocus(root, () => {
      drawRows(data, all);
      drawFoot(data);
    });
  }

  // Where the page was when a repo opened over the list (a narrow host shows one of the two), so
  // Back returns to the same place. The card hides the list after this runs, so the read is true there; the Ship
  // tab may have hidden it already, so it says where the page was.
  let before: { scroller: Element; top: number } | null = null;
  let { picked, reveal } = getGit();
  const changed = (): void => {
    const next = getGit();
    if (next.picked && !picked) {
      const scroller = scrollerOf(root);
      before = ship?.openedAt() ?? { scroller, top: scroller.scrollTop };
    }
    // A press on Back always returns. A repo that closed by itself moves the page and the focus only for
    // someone who was in the card, or whose list was hidden under the repo, not for one who has moved on.
    const here = !ship?.leaving() && (!next.dropped || !root.getClientRects().length || Boolean(document.activeElement?.closest(".gr-list, .gr-pane")));
    const back = !next.picked && picked && here ? { repo: picked, at: before } : null;
    const revealed = next.reveal !== reveal;
    ({ picked, reveal } = next);
    draw();
    if (!back && !revealed) return;
    queueMicrotask(() => {
      if (back?.at) back.at.scroller.scrollTop = back.at.top;
      const lost = document.activeElement === document.body || document.activeElement === null;
      // Its row, else the closest thing to it: the fold it sits in, else the filter that hides it.
      if (back && lost && !focusOn(root, `repo:${back.repo}`) && !focusOn(root, "quiet")) filterButton.focus({ preventScroll: true });
      if (revealed && root.getBoundingClientRect().top < 0) root.scrollIntoView?.({ block: "start" });
    });
  };
  host.append(root);
  draw();
  const stop = onGit(changed);
  return () => {
    stop();
    pop.close();
    root.remove();
  };
}
