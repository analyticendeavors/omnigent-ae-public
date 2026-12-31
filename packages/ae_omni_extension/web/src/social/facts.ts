// "Facts and sources" on the open post (2026-12-22): each claim of the text with the page that says it, and the check
// of a text the owner wrote or changed. Titles, claims and addresses come from a model that read web pages: they go
// in as text only, and an address becomes a link only when it is a page of the documentation sites below or of the
// places the server names as the owner's own.

import type { ExtensionContext } from "@omnigent/extension-sdk";
import { AeRequestError, checkSocialPost, describeError, fetchSocialSlot, type SocialCheck, type SocialSlotDetail, type SocialSource } from "../api";
import { el } from "../dom";
import { alertTriangleIcon, checkIcon, chevronDownIcon, chevronUpIcon, plusIcon, refreshIcon, toneIcon } from "../icons";
import { withTimeout } from "../requestTimeout";
import { checkedOf, noteChecked, wordsOf } from "./checked";
import type { PostSaver } from "./postSave";
import { activeRequest, checking, countChars, DRAFT_POLL_MS, isGone, LIMIT } from "./postText";

/** What is folded of a post's facts, kept while the page is open: whether they show, and whether the ones with a source do. */
interface Fold {
  open?: boolean;
  all?: boolean;
}
const folds = new Map<string, Fold>();
/** For tests: no post was folded yet. */
export const resetFolds = (): void => folds.clear();

const SITES: Record<string, string> = { "learn.microsoft.com": "Microsoft Learn", "docs.databricks.com": "Databricks docs" };

/** An own page's address: a host, plain path segments (never "." or ".."), maybe a #part. No query, percent sign or port. */
const PLAIN = /^https:\/\/([a-z0-9.-]+)((?:\/(?!\.\.?(?:[\/#]|$))[\w.-]+)*\/?)(?:#[^\\%\p{C}\p{Z}]*)?$/u;
/** The server's limit on a source link (social_sources.MAX_SOURCE_URL), in code points as it counts them. */
const MAX_SOURCE_URL = 500;
/** What *address* is among *own* places (`github.com/<owner>/<repo>` or a host), by the server's rule (social_sources).
 *  It is matched as written: URL() would resolve ".." first. */
function ownSite(address: string, own: string[]): string | null {
  const [, host, path] = PLAIN.exec(address) ?? [];
  if (!host || [...address].length > MAX_SOURCE_URL) return null;
  if (host !== "github.com") return own.includes(host) ? "Your website" : null;
  const inRepo = own.some((place) => {
    if (!place.startsWith("github.com/")) return false;
    const base = place.slice("github.com".length);
    const rest = path.slice(base.length);
    return path.startsWith(base) && (rest === "" || (rest.startsWith("/blob/main/") && !rest.endsWith("/")));
  });
  return inRepo ? "Your repo" : null;
}

/** Areas of Microsoft Learn that hold what its visitors write, right after the language: profiles, collections, plans, the archive with the old forums. */
const VISITORS = new Set(["users", "collections", "plans", "archive"]);
/** A page the public writes, by the server's rule (social_sources): it is no documentation, whatever its address says. */
function byVisitors(url: URL): boolean {
  if (url.hostname !== "learn.microsoft.com") return false;
  let path = url.pathname;
  for (let next = decodeURIComponent(path); next !== path; next = decodeURIComponent(path)) path = next;
  const parts = path.toLowerCase().split(/[\\/]+/).filter(Boolean);
  if (/^[a-z]{2,3}(-[a-z0-9]{2,8}){1,2}$/.test(parts[0] ?? "")) parts.shift();
  return parts.includes("answers") || VISITORS.has(parts[0]);
}

/** The page of *source* and its site's name, or null when it is not a plain https page of a known site or of *own*. */
export function sourceLink(source: SocialSource | undefined, own: string[] = []): { url: string; site: string; title: string } | null {
  if (typeof source?.url !== "string") return null;
  try {
    const url = new URL(source.url);
    if (url.protocol !== "https:" || url.username || url.password || url.port || byVisitors(url)) return null;
    const site = Object.hasOwn(SITES, url.hostname) ? SITES[url.hostname] : ownSite(source.url, own);
    return site ? { url: url.href, site, title: String(source.title ?? "").trim() || url.hostname + url.pathname } : null;
  } catch {
    return null;
  }
}

const timeOf = (iso: string, tz: string): string => new Date(iso).toLocaleString("en-US", { month: "short", day: "numeric", hour: "numeric", minute: "2-digit", timeZone: tz });
const HASHTAG = /^#[A-Za-z][A-Za-z0-9_]{1,49}$/;

/** The suggested hashtags *text* does not have yet. */
export function newHashtags(check: SocialCheck | null | undefined, text: string): string[] {
  const has = new Set((text.match(/#\w+/g) ?? []).map((t) => t.toLowerCase()));
  return (check?.hashtags ?? []).filter((t) => HASHTAG.test(t) && !has.has(t.toLowerCase()) && !!has.add(t.toLowerCase())).slice(0, 3);
}

/** *text* with *tags* at its end: on its last line when that has only hashtags, else on a line of their own. */
export function withHashtags(text: string, tags: string[]): string {
  const body = text.trimEnd();
  const last = body.split("\n").at(-1) ?? "";
  return `${body}${/^\s*#\w+(\s+#\w+)*$/.test(last) ? " " : "\n\n"}${tags.join(" ")}`;
}

export interface FactsHooks {
  context: ExtensionContext;
  slot: SocialSlotDetail;
  saver: PostSaver;
  tz: string;
  /** The text on screen. */
  text: () => string;
  setText: (value: string) => void;
  /** The box listens now, so a check starts at once. */
  atOnce: () => boolean;
  /** This drawing is still the one on screen. */
  live: () => boolean;
  say: (words: string, tone: "error" | "info" | "ok") => void;
  clear: () => void;
  /** The check, its facts or the first comment changed: draw the column again. */
  moved: () => void;
  /** The post is not there any more. */
  gone: () => void;
  press: (key: string, label: string, title: string, icon: Element | null, onClick: () => void | Promise<void>, options?: { disabled?: boolean }) => HTMLButtonElement;
  label: (words: string) => HTMLElement;
}

export interface FactsPart {
  /** What the drawing depends on. */
  key: () => unknown;
  nodes: () => HTMLElement[];
  /** Read the check, the facts and the first comment again; the text on screen is left alone. */
  refresh: () => Promise<void>;
  /** A save landed. */
  saved: () => void;
  stop: () => void;
}

export function buildFacts(hooks: FactsHooks): FactsPart {
  const { context, slot, saver, tz } = hooks;
  let timer: ReturnType<typeof setTimeout> | null = null;
  let stopped = false;
  /** The button was pressed: the text is being saved, then the check asked for. */
  let asking = false;
  /** Reads overlap (a poll, a changed picture): only the newest counts. */
  let turn = 0;
  /** The saved words the newest read was started for: an answer for older ones is dropped by the read that follows a save. */
  let readFor = checkedOf(slot).seen;

  const planned = slot.state === "planned";
  /** The text on screen is not the one the facts were read from. */
  const changed = (): boolean => {
    if (!planned) return false;
    // Never against the saved text: a save would make the old facts look current again.
    if (slot.check) return wordsOf(hooks.text()) !== checkedOf(slot).read;
    if (wordsOf(hooks.text()) !== wordsOf(slot.draft?.text ?? "")) return true;
    return !!slot.draft && (slot.draft.by === "reid" || slot.draft.edited);
  };
  /** A text the owner wrote or changed, or one that was checked before. */
  const canCheck = (): boolean => planned && slot.check !== undefined && !activeRequest(slot) && !!hooks.text().trim() && (!!slot.check || slot.draft?.by === "reid" || !!slot.draft?.edited || saver.unsaved);

  const wait = (missed = false) => {
    if (timer !== null) clearTimeout(timer);
    timer = stopped || !planned || !(missed || checking(slot.check)) ? null : setTimeout(() => void refresh(), DRAFT_POLL_MS);
  };
  async function refresh(): Promise<void> {
    const mine = ++turn;
    readFor = wordsOf(slot.draft?.text ?? "");
    let missed = false;
    try {
      const next = await withTimeout(fetchSocialSlot(context, slot.id));
      if (stopped || !hooks.live() || mine !== turn) return;
      noteChecked(next, slot);
      slot.check = next.check;
      slot.sources = next.sources;
      slot.facts = next.facts;
      slot.own_sources = next.own_sources;
      // A picture picked meanwhile has its own link: its own read follows.
      if ((next.visual_choice ?? null) === (slot.visual_choice ?? null)) slot.first_comment_text = next.first_comment_text;
      hooks.moved();
    } catch (error) {
      if (isGone(error)) {
        if (!stopped && hooks.live() && mine === turn) hooks.gone();
        return; // no post, so no next tick
      }
      missed = true; // tried again on the next tick
    }
    if (mine === turn) wait(missed);
  }
  /** Other words are on the server now: whether the check still holds, and what the first comment may name, is read again. */
  const saved = () => {
    if (stopped || !planned || saver.saving || !(slot.check || slot.facts?.length || slot.sources?.length)) return;
    if (wordsOf(slot.draft?.text ?? "") !== readFor) void refresh();
  };

  const ask = async () => {
    if (asking || checking(slot.check)) return;
    hooks.clear();
    if (countChars(hooks.text()) > LIMIT) return hooks.say(`Shorten the text to ${LIMIT.toLocaleString("en-US")} characters first: the check reads the saved text.`, "error");
    asking = true;
    hooks.moved();
    try {
      // The box reads the saved text, so what is typed is saved first, and a save on its way has to land.
      if (!saver.idle && !(await saver.flush())) return hooks.say("Not checked: the text could not be saved first. Save it, then check it.", "error");
      await withTimeout(checkSocialPost(context, slot.id));
      slot.check = { state: "queued", error: null, at: null, stale: slot.check?.stale ?? false, hashtags: [] };
    } catch (error) {
      // 409: another window asked already, or the queue is full. The read below shows which.
      if (!stopped) hooks.say(`Could not ask for a check (${describeError(error)}).`, "error");
      if (!(error instanceof AeRequestError && error.status === 409)) return;
    } finally {
      asking = false;
      if (!stopped) hooks.moved();
    }
    if (!stopped) await refresh();
  };

  const row = (icon: SVGElement, tone: string, said: string, text: string, under: Array<Node | string>) =>
    el("li", { class: `st-fact is-${tone}` }, icon, el("span", {}, el("span", { class: "sr-only" }, `${said}: `), text, el("small", {}, ...under)));
  const anchor = (link: { url: string; title: string }): HTMLElement => {
    const a = el("a", { href: link.url, target: "_blank", rel: "noopener noreferrer", title: `Open in a new tab: ${link.url}` }, link.title);
    a.addEventListener("click", (event) => {
      // The page's frame may not open tabs by itself: the host does.
      event.preventDefault();
      hooks.clear();
      context.navigation.openExternal(link.url).catch((error: unknown) => hooks.say(`Could not open the page (${describeError(error)}). Its address: ${link.url}`, "error"));
    });
    return a;
  };

  const fold = (): Fold => folds.get(slot.id) ?? {};
  const setFold = (next: Fold) => {
    folds.set(slot.id, { ...fold(), ...next });
    hooks.moved();
  };
  const sourced = (rows: HTMLElement[]) => el("ul", { class: "st-facts is-sourced" }, ...rows);
  /** The heading with its counts, and under it what is open: the facts to check, then the ones with a source. */
  const foldable = (found: HTMLElement[], toCheck: HTMLElement[], against: number, own: boolean, read: HTMLElement[]): HTMLElement[] => {
    if (!found.length && !toCheck.length) return read.length ? [hooks.label("Facts and sources"), el("ul", { class: "st-facts" }, ...read)] : [];
    const { open = toCheck.length > 0, all = false } = fold();
    const missing = toCheck.length - against;
    const head = el(
      "button",
      { type: "button", class: "st-facts-h", "aria-expanded": String(open), "data-k": "facts", title: open ? "Fold the facts" : "Show the facts" },
      el("b", {}, "Facts and sources"),
      el(
        "span",
        { class: "st-facts-n" },
        found.length ? el("span", { class: "is-ok" }, `${found.length} found`) : null,
        missing ? el("span", { class: "is-warn" }, `${missing} to check`) : null,
        // "docs" only when every page that disagrees is documentation.
        against ? el("span", { class: "is-err" }, own ? `${against} ${against > 1 ? "disagree" : "disagrees"}` : against > 1 ? `${against} docs disagree` : "docs disagree") : null,
      ),
      open ? chevronUpIcon(16) : chevronDownIcon(16),
    );
    head.addEventListener("click", () => setFold({ open: !open }));
    if (!open) return [head];
    const rest = [...found, ...read];
    if (!toCheck.length) return [head, sourced(rest)];
    const list = el("ul", { class: "st-facts" }, ...toCheck);
    if (!rest.length) return [head, list];
    const what = found.length ? `${found.length} with a source` : `${read.length} other ${read.length > 1 ? "pages" : "page"} read`;
    const more = el("button", { type: "button", class: "st-facts-more", "aria-expanded": String(all), "data-k": "facts-all" }, `${all ? "Hide" : "Show"} the ${what}`, all ? chevronUpIcon(16) : chevronDownIcon(16));
    more.addEventListener("click", () => setFold({ all: !all }));
    return all ? [head, list, more, sourced(rest)] : [head, list, more];
  };

  const nodes = (): HTMLElement[] => {
    const facts = slot.facts ?? [];
    const sources = slot.sources ?? [];
    const places = slot.own_sources ?? [];
    // By address without the #part: the same page may be listed twice.
    const page = (s?: SocialSource) => String(s?.url ?? "").split("#")[0];
    const used = new Set(facts.flatMap((f) => (f.source === null ? [] : page(sources[f.source]))));
    let against = 0;
    let own = false;
    const found: HTMLElement[] = [];
    const toCheck: HTMLElement[] = [];
    for (const fact of facts) {
      const link = fact.source === null ? null : sourceLink(sources[fact.source], places);
      if (link && fact.against) {
        against += 1;
        const yours = link.site.startsWith("Your ");
        own ||= yours;
        toCheck.push(row(toneIcon("err"), "err", yours ? `${link.site} disagrees` : "Docs disagree", fact.text, [`${yours ? link.site : "The docs"} ${yours ? "says" : "say"}: "${fact.against}"`, el("br"), anchor(link), `, ${link.site}`]));
      } else if (link) found.push(row(checkIcon(), "ok", "Found", fact.text, [anchor(link), `, ${link.site}`]));
      else toCheck.push(row(alertTriangleIcon(), "warn", "Not found", fact.text, ["No page found that says this. Check it, or cut it."]));
    }
    // Pages read for the text that no single claim points at.
    const others = sources.flatMap((s) => (used.has(page(s)) ? [] : (sourceLink(s, places) ?? [])));
    const read = others.map((o) => el("li", { class: "st-fact" }, el("span", { class: "st-fact-dot", "aria-hidden": "true" }), el("span", {}, el("small", {}, "Also read: ", anchor(o), `, ${o.site}`))));
    const list = foldable(found, toCheck, against, own, read);

    const { check } = slot;
    const waiting = asking || checking(check);
    const old = !waiting && (facts.length > 0 || check?.state === "done") && changed();
    let words = "";
    let error = false;
    if (asking) words = "Asking for a check...";
    else if (check?.state === "queued") words = hooks.atOnce() ? "Queued: the check starts at once." : "Queued: the check starts within 5 minutes.";
    else if (checking(check)) words = "Checking the text now. It takes about a minute; the text stays as it is.";
    else if (old && (!check || check.state === "done")) words = check ? "The text changed since this check. Check it again." : "The text changed since these were found.";
    else if (check?.state === "done") words = `Checked${check.at ? ` ${timeOf(check.at, tz)}` : ""}.${facts.length ? "" : " It found no facts to look up."}`;
    else if (check) {
      words = `The check did not finish${check.error ? `: ${check.error}` : check.state === "expired" ? ": the box did not pick it up in time" : check.state === "lost" ? ": the box stopped answering" : ""}.${old ? " The facts above are from an older text." : ""}`;
      error = true;
    }
    const tags = planned && check?.state === "done" ? newHashtags(check, hooks.text()) : [];
    const add = tags.length
      ? el(
          "div",
          { class: "st-fact-tags" },
          el("span", {}, el("small", {}, "Suggested hashtags"), el("b", {}, tags.join(" "))),
          hooks.press("add-hashtags", "Add", `Put ${tags.length === 1 ? "this hashtag" : "these hashtags"} at the end of the text`, plusIcon(16), () => {
            hooks.clear();
            const next = withHashtags(hooks.text(), tags);
            if (countChars(next) > LIMIT) return hooks.say(`There is no room: the text would be over ${LIMIT.toLocaleString("en-US")} characters.`, "error");
            hooks.setText(next);
          }),
        )
      : null;
    const button =
      canCheck() || waiting
        ? hooks.press("check-post", check && !waiting ? "Check again" : "Check facts and hashtags", "Have the box look for a page behind each fact and suggest hashtags. It saves the text first and never changes it", refreshIcon(), ask, { disabled: waiting })
        : null;
    button?.classList.add("st-fact-check");
    if (!list.length && !words && !button) return [];
    return [...(list.length ? list : [hooks.label("Facts and sources")]), words ? el("p", { class: `st-fact-say${error ? " is-error" : old ? " is-old" : ""}`, role: "status" }, words) : null, add, button].filter((n): n is HTMLElement => n !== null);
  };

  wait();
  return {
    key: () => [slot.facts, slot.sources, slot.check, slot.first_comment_text, asking, changed(), canCheck(), newHashtags(slot.check, hooks.text()), hooks.atOnce(), fold().open, fold().all],
    nodes,
    refresh,
    saved,
    stop: () => {
      stopped = true;
      if (timer !== null) clearTimeout(timer);
    },
  };
}
