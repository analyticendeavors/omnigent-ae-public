// One band of the Overview board (vote admin-tabs-r2, 1D, 2026-12-23): an area at the left, its worst items as cells,
// then "N more" or "Open tab". overviewBoard.ts reads the stores, keeps the states and gives the focus back.
//
// Why: the cards before it named each source with a count, so the owner had to open a tab to learn what waited.
// The words of a cell are the ones its tab says (needsCards.ts). A phone shows two cells where a wider board shows
// three, by style.css alone, so both counts of what is left are in the page and one of them shows.

import { areaById } from "./areas";
import type { AttentionItem, AttentionSource } from "./api";
import { getAttention } from "./attentionStore";
import { REVEAL_CARD_EVENT } from "./cardNav";
import { el } from "./dom";
import { chevronRightIcon } from "./icons";
import { metaOf, statusOf, titleOf, worstFirst } from "./needsCards";
import { ageText } from "./needsMore";
import { AREA_OF, areaCounts, areaLabel, sourceList, unknownLines, unreadSentence } from "./needsModel";
import { selectStream } from "./livestreams/card";
import { selectEpisode } from "./shorts/card";
import { isOff as shortsOff, type ShortsAnswer } from "./shorts/model";
import { openShortsReview, reviewVideoOf } from "./shortsReview/nav";
import { getSummary } from "./socialSummary";
import type { Domain, DomainId } from "./tiles";

const CELLS = 3;
const PHONE_CELLS = 2;

export interface BandOptions {
  /** Open an area's tab. */
  openTab: (area: DomainId) => void;
  /** True when *area* has a tab (a band with nowhere to go is drawn as plain text, never a dead button). */
  hasTab: (area: DomainId) => boolean;
  /** Show *area*'s tab with *item* in view and focused, or *source* when no item is given or it has left. */
  openSource: (area: DomainId, source: AttentionSource, item?: AttentionItem) => void;
}

/** "2 urgent, 4 to review": the counts in words, for a name or a heading. */
export function countWords(urgent: number, review: number): string {
  return [urgent ? `${urgent} urgent` : "", review ? `${review} to review` : ""].filter(Boolean).join(", ");
}

/** The open tasks of a stream by name: "Thumbnail, Guest confirm and 4 more". */
function taskWords(tasks: string[]): string {
  const rest = tasks.length - 2;
  return rest > 0 ? `${tasks.slice(0, 2).join(", ")} and ${rest} more` : tasks.join(", ");
}

/** The grey facts. A Social item says when it is due, so its time on the list stays out. */
function factsOf(item: AttentionItem, status: string): string {
  const age = AREA_OF[item.source] === "social" ? "" : ageText(item);
  return [metaOf(item, age, status), taskWords(item.tasks ?? [])].filter(Boolean).join(" · ");
}

/**
 * The band of *domain*. *items* are its counted items in the tab's order, *missed* its sources that the last read
 * could not read: they share one cell, which is always in sight. The cell says why in the server's words, since the
 * Social tab has no place that shows them.
 */
export function areaBand(domain: Domain, items: AttentionItem[], missed: AttentionSource[], options: BandOptions): HTMLElement {
  const { urgent, review } = areaCounts(domain.id) ?? { urgent: 0, review: 0 };
  const total = urgent + review;
  const name = areaLabel(domain.id);
  const linked = options.hasTab(domain.id);
  const press = (attrs: Record<string, string>, focus: string, go: () => void, ...children: Array<Node | string | null>): HTMLElement => {
    const node = el(linked ? "button" : "div", { ...(linked ? { type: "button", "data-ob-focus": focus } : {}), ...attrs }, ...children);
    if (linked) node.addEventListener("click", go);
    return node;
  };
  const openTab = (): void => options.openTab(domain.id);

  const head = press(
    { class: "ob-head", ...(linked ? { "aria-label": `Open the ${name} tab`, title: `Open the ${name} tab` } : {}) },
    `head:${domain.id}`,
    openTab,
    el("span", { class: "rail-icon", "aria-hidden": "true" }, domain.icon()),
    el(
      "span",
      { class: "ob-who" },
      el("span", { class: "ob-area" }, domain.label),
      total ? el("span", { class: "ob-n" }, total === 1 ? "1 item" : `${total} items`) : null,
    ),
    linked ? el("span", { class: "ob-chev ob-phone", "aria-hidden": "true" }, chevronRightIcon()) : null,
  );

  const taken = missed.length ? 1 : 0;
  const ranked = worstFirst(items);
  const ordered = [...ranked.filter((item) => item.tone === "urgent"), ...ranked.filter((item) => item.tone !== "urgent")];
  const shown = ordered.slice(0, CELLS - taken);
  const onPhone = Math.min(shown.length, PHONE_CELLS - taken);
  // A registered area draws its own cells, which may stand for several items each.
  const own = areaById(domain.id);
  const sits = own?.bandCells(items, linked ? (item) => options.openSource(domain.id, item.source, item) : null) ?? null;
  const cells = sits?.cells ?? shown.map((item, at) => {
    const status = statusOf(item);
    const facts = factsOf(item, status.words);
    const title = titleOf(item);
    return press(
      { class: `ob-cell${at < onPhone ? "" : " ob-wide"}`, "data-id": item.id, title: [title, status.words, facts].filter(Boolean).join(" · ") },
      `item:${item.id}`,
      () => options.openSource(domain.id, item.source, item),
      el("span", { class: "ob-t" }, title),
      el("span", { class: "ob-m" }, el("span", { class: "ob-st", "data-tone": status.tone }, status.words), facts ? ` · ${facts}` : null),
    );
  });
  if (missed.length) {
    const lines = unknownLines(getAttention().data).filter((line) => line.source && missed.includes(line.source));
    const words = unreadSentence(lines.map((line) => line.words).join(". "));
    const names = sourceList(missed);
    cells.push(
      press(
        { class: "ob-cell is-unread", "data-source": missed[0]!, title: `${names}: ${words}` },
        `unread:${domain.id}`,
        () => options.openSource(domain.id, missed[0]!),
        el("span", { class: "ob-t" }, names),
        el("span", { class: "ob-m" }, words),
      ),
    );
  }

  const left = (count: number): string => (total > count ? `${total - count} more` : linked ? "Open tab" : "");
  const wide = left(sits ? sits.covered : shown.length);
  const phone = sits ? wide : left(onPhone);
  // "N more" lands on the first item this width does not show: style.css alone knows the width, so ask the cell
  // only a wide board draws. "Open tab" just opens the tab.
  const showRest = (): void => {
    const wideOnly = cells.find((cell) => cell.classList.contains("ob-wide"));
    const narrow = !!wideOnly && getComputedStyle(wideOnly).display === "none";
    const next = sits ? undefined : ordered[narrow ? onPhone : shown.length];
    if (next) options.openSource(domain.id, next.source, next);
    else openTab();
  };
  const end = wide || phone
    ? press(
        // On a phone the head has the chevron, so the last line shows there only when items are left.
        { class: `ob-end${total > (sits ? sits.covered : onPhone) ? "" : " ob-wide"}` },
        `end:${domain.id}`,
        showRest,
        ...(wide === phone ? [el("span", {}, wide)] : [el("span", { class: "ob-wide" }, wide), el("span", { class: "ob-phone" }, phone)]),
        linked ? el("span", { class: "sr-only" }, `: ${name}`) : null,
        linked ? el("span", { class: "ob-chev", "aria-hidden": "true" }, chevronRightIcon()) : null,
      )
    : null;

  const words = [countWords(urgent, review), missed.length ? `${sourceList(missed)} could not be read` : ""].filter(Boolean).join(", ");
  return el("section", { class: "ob-band", "data-area": domain.id, "aria-label": `${name}: ${words}` }, head, el("div", { class: `ob-cells${own ? ` ${own.bandClass}` : ""}` }, ...cells, end));
}

/** The place of the Social tab's own list that holds a source, for an item the list does not name. */
const SOCIAL_PLACE: Partial<Record<AttentionSource, string>> = { social: "posts", streams: "streams", studio: "shorts", shorts: "shorts", videos: "videos" };

/** The ids of the Shorts of one episode that are ready to link, from the tracker the Shorts card read. */
function readyShorts(episode: string): string[] {
  const answer = getSummary().shorts.answer;
  if (!answer || shortsOff(answer as ShortsAnswer)) return [];
  const tracked = (answer as { episodes?: Array<{ id: string; shorts?: Array<{ id: string; status: string }> }> }).episodes ?? [];
  return (tracked.find((one) => one.id === episode)?.shorts ?? []).filter((short) => short.status === "ready").map((short) => short.id);
}

/**
 * A post that the list and this week's calendar do not draw (posted earlier, or folded into a full day): look for
 * its chip in these four weeks and then the four before, opening full days. Not found: the calendar is back on today.
 */
function calendarChip(panel: ParentNode, find: () => HTMLElement | null): HTMLElement | null {
  const press = (selector: string): boolean => {
    const node = panel.querySelector<HTMLElement>(selector);
    node?.click();
    return !!node;
  };
  press(".st-today");
  for (const back of [false, true]) {
    if (back && !press('[data-open="cal:prev"]')) break;
    while (!find() && press('.st-day-more[aria-expanded="false"]'));
    const chip = find();
    if (chip) return chip;
  }
  press(".st-today");
  return null;
}

/**
 * True when the Shorts review in *panel* holds typed text that is not saved: redrawing or leaving it would lose the
 * text, so the field is brought into sight and focused, with every closed fold around it opened.
 */
function heldByReview(panel: HTMLElement): boolean {
  const fields = panel.querySelectorAll<HTMLInputElement | HTMLTextAreaElement>(".srv :is(textarea, input:not([type]), input[type=text])");
  const unsaved = [...fields].find((field) => field.value !== field.defaultValue);
  if (!unsaved) return false;
  for (let at = unsaved.parentElement; at; at = at.parentElement) if (at instanceof HTMLDetailsElement) at.open = true;
  unsaved.scrollIntoView?.({ block: "center" });
  unsaved.focus({ preventScroll: true });
  return true;
}

/**
 * Leave the Shorts review in *panel*, which hides the tab's body, the way "Open card" does. False when it stays:
 * it holds unsaved text.
 */
export function leaveReview(panel: HTMLElement): boolean {
  if (heldByReview(panel)) return false;
  if (panel.querySelector(".srv")) panel.dispatchEvent(new CustomEvent(REVEAL_CARD_EVENT));
  return true;
}

/**
 * Put the Social tab's channel switch (AE, HC) on Both, by its own button. An item does not say its channel, so this
 * is for a post that a first search did not find. "asking": the tab has not switched, it asks about unsaved text first.
 */
function showBothChannels(panel: ParentNode): "switched" | "asking" | "both" {
  const both = (): HTMLElement | null => panel.querySelector<HTMLElement>('button[data-open="filter:all"]');
  if (both()?.getAttribute("aria-pressed") !== "false") return "both";
  both()!.click();
  return both()?.getAttribute("aria-pressed") === "true" ? "switched" : "asking";
}

/**
 * Open *item* on the Social tab, which draws its own page in *panel* and no Needs you list: the Shorts review through
 * its own opener, anything else through the button the tab's list or calendar already has for it, else its place.
 */
export function openOnSocial(panel: HTMLElement, source: AttentionSource, item?: AttentionItem): void {
  const video = item?.source === "shorts" ? reviewVideoOf(item.id) : null;
  if (heldByReview(panel)) return;
  if (video && openShortsReview(video)) return;
  leaveReview(panel);
  const slot = item?.slot ?? item?.dbx_slot;
  const episode = item?.source === "studio" ? item.id.replace(/^studio:/, "") : "";
  // An episode still to go public is on the calendar; a public one is listed by its Shorts that are ready to link.
  const own = slot
    ? [`post:${slot}`]
    : item?.source === "streams"
      ? [item.id.replace(/^streams:/, "stream:")]
      : episode
        ? [`episode:${episode}`, ...readyShorts(episode).map((id) => `link:${id}`)]
        : item?.slug
          ? [`video:${item.slug}`]
          : [];
  const place = `place:${item?.kind === "yt-comments" ? "comments" : SOCIAL_PLACE[source]}`;
  const find = (id: string): HTMLElement | null => panel.querySelector<HTMLElement>(`button[data-open="${CSS.escape(id)}"]`);
  const drawn = (): HTMLElement | null => own.map(find).find((node) => node) ?? null;
  const search = (): HTMLElement | null => drawn() ?? (slot ? calendarChip(panel, drawn) : null);
  let target = search();
  if (!target && own.length) {
    const channels = showBothChannels(panel);
    if (channels === "asking") return;
    if (channels === "switched") target = search();
  }
  if (target) return target.click();
  // Several blog posts have no button of their own: the Videos list must not hide them behind the other channel.
  if (source === "videos" && !own.length && showBothChannels(panel) === "asking") return;
  find(place)?.click();
  // The list shows only a few Shorts: the place itself still opens on the asked episode.
  if (episode) selectEpisode(episode);
  // So does the schedule: the list stops at three weeks and the calendar at four, a guest is asked for at five.
  if (item?.source === "streams") selectStream(item.id.replace(/^streams:/, ""));
}
