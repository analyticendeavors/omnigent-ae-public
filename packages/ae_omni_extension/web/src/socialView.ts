// The Social card's full view (2026-11-06, part 2): the Pop out button opens it over the Admin
// Center (a full sheet on a phone). Three tabs, Week, Month and Scorecard, a queue of posts not
// posted yet (overdue first), an editor for one post and a Settings fold.
//
// It is kept live while open the way the box health dialog is: the card draws, then calls
// `pushSocialView` with the newest answer, and the calendar, queue and scorecard redraw from it.
// The editor and the Settings fold are never redrawn by a read, so typing is never lost.
//
// Phone redesign (2026-11-06): the bar is two rows (tabs with a filter menu and a gear, then the
// range), the Week tab is one agenda list, the Month tab is a grid of dots with the picked day's
// posts under it, and the editor is a screen of its own with a back link. "Phone" is the width
// in socialWords.ts `PHONE_MAX`, re-read when the width changes.
//
// Three panes (2026-12-03): the Week tab is the posts grouped by day on the left (socialPanes.ts),
// the open post's text in the middle and its picture and files on the right, using the whole
// window. The lists under the calendar ("Posts on <day>", "Not posted yet") are gone: they
// repeated every post the list already shows. Overdue posts are a red "N overdue" pill in the bar
// that filters the list to late posts. The Month tab keeps its grid; a click on a post or a day
// there opens it in the Week tab. On a phone the panes take turns: the list, then the open post
// as a screen of its own.
//
// Comments tab (2026-12-09): YouTube comments waiting for a reply (socialComments.py on the server,
// socialComments.ts here). The card reads them beside the Social answer and pushes them with
// `pushSocialComments`; the tab and the compact card's Comments tile open it. Its count pills sit
// in the top row beside "Both channels" (answer cards, 2026-12-09).

import type { ExtensionContext } from "@omnigent/extension-sdk";
import type { SocialComments, SocialSlot, SocialView } from "./api";
import { isBusy } from "./social/postLock";
import {
  addDays,
  addMonths,
  type DayKey,
  dayKeyOf,
  drawCalendar,
  type Filter,
  matches,
  monthName,
  weekRange,
} from "./calendar";
import { openDialog, type OpenDialog } from "./dialog";
import { el, notice, replaceChildren } from "./dom";
import {
  alertTriangleIcon,
  checkIcon,
  chevronLeftIcon,
  chevronRightIcon,
  filterIcon,
  plusIcon,
  settingsIcon,
} from "./icons";
import { agendaCard, agendaDay } from "./socialAgenda";
import { drawList, isLate, scrollToDay } from "./socialPanes";
import { commentsPane, heldLine, toReply, type CommentsPane } from "./socialComments";
import { closePost, leavePost, markOpenPosted, openPost } from "./social/post";
import { attachPopover, type Popover } from "./socialMenu";
import { probeShare } from "./socialShare";
import { activeBanner, announceBanner, bannerNode, onBannerChange } from "./socialPosted";
import type { Filter as PlaceFilter } from "./social/model";
import { composerBusy, composing, focusComposer, followChannel, openComposer, putAwayComposer, redrawComposer } from "./social/newPost";
import { drawScorecard } from "./socialScore";
import { drawSettings } from "./socialSettings";
import { overdueCount, CHANNEL_FULL_NAMES, isPhone, PHONE_MAX, slotTitle, STAGE_EVENT, warnings, watchPhone } from "./socialWords";

export type Tab = "week" | "month" | "score" | "comments";

/** What the Social tab's stage shows of this view (2026-12-21); null while the tab shows something else. */
export type StageAt =
  | { at: "post"; slotId: string }
  | { at: "new"; channel?: "ae" | "hc"; filter?: PlaceFilter; pick?: string }
  | { at: "comments"; id?: string }
  | { at: "score" }
  | { at: "settings" };

export interface StageHooks {
  /** Where the view is drawn: no backdrop, no focus trap, no title bar, no tab strip. */
  into: HTMLElement;
  /** The view moved by itself: a saved New post opened, or a post or New post was closed (null). */
  moved: (at: StageAt | null) => void;
  /** Post late in Stats: open this post. */
  openPost: (slotId: string) => void;
  /** "Draft it for me" on an expert post with no text: New post, with its idea line for that post's topic. */
  pickTopic: (slotId: string) => void;
  /** Where Posted on *slotId* leads: the next late post, or the calendar. */
  leadsTo: (slotId: string) => "late" | "calendar";
  /** *slotId* was marked posted and the posts were read again: go there. *undo* puts it back in the plan. */
  posted: (slotId: string, undo: () => Promise<void>) => void;
  /** *slotId* does not exist any more: say *words*, and go where *out* or else the head's back button leads. */
  deleted: (slotId: string, words: string, out: (() => void) | null) => void;
}

interface Open {
  dialog: OpenDialog;
  /** Set when the view is drawn in the Social tab's stage instead of a pop-up. */
  stage: StageHooks | null;
  at: StageAt | null;
  body: HTMLElement;
  /** Whether the last banner notice went out while the stage showed a part of this view (tellBanner). */
  told: boolean;
  /** The New post that is open or whose save is ending: a save's ending touches only its own. */
  composer: object | null;
  /** Settings holds typing that is not saved, or a save still running: opening it again must not redraw it. */
  settingsUnsaved: (() => boolean) | null;
  context: ExtensionContext;
  refresh: (fresh?: boolean) => Promise<void>;
  view: SocialView;
  error: unknown;
  tab: Tab;
  filter: Filter;
  day: DayKey;
  selected: DayKey | null;
  slotId: string | null;
  /** New post is open (2026-12-04): its time and page, for the list's dashed row. */
  newPost: { due: number; meta: string } | null;
  /** The pop-up only: what became of the post that was open, until another one opens. */
  note: string | null;
  /** The bar's overdue pill is on: the list shows only late posts, from any week. */
  lateOnly: boolean;
  /** Days whose "N skipped" line is unfolded. */
  unfolded: Set<DayKey>;
  settingsOpen: boolean;
  /** The page is phone-wide now (see PHONE_MAX); re-read when the width changes. */
  phone: boolean;
  filterMenu: { pop: Popover; items: Array<[Filter, HTMLButtonElement]>; button: HTMLButtonElement; dot: HTMLElement };
  gear: HTMLButtonElement;
  /** The Comments tab's pane, built once (its open reply survives a read). */
  comments: CommentsPane;
  stop: Array<() => void>;
  parts: {
    bar: HTMLElement;
    tabs: HTMLElement;
    tools: HTMLElement;
    nav: HTMLElement;
    warns: HTMLElement;
    banner: HTMLElement;
    left: HTMLElement;
    list: HTMLElement;
    empty: HTMLElement;
    main: HTMLElement;
    queue: HTMLElement;
    dayList: HTMLElement;
    editor: HTMLElement;
    settings: HTMLElement;
    status: HTMLElement;
    commentsPane: HTMLElement;
    layout: HTMLElement;
  };
}

let current: Open | null = null;
/** The stage's view while no tab shows it: its panes, off the page, with the typed replies, Quick thanks lines and
 *  Settings in them. The next stage takes it up again. Nothing in it runs meanwhile, and the pop-up never uses it. */
let parked: Open | null = null;
/** The card's newest read failed (or null): a view opened after it says so too. */
let latestError: unknown = null;
/** For tests: the next stage starts empty. */
export const resetParkedView = (): void => void (parked = latestError = null);
/** The newest comments read, kept while the view is closed so it opens with them. */
let latestComments: { data: SocialComments | null; error: unknown } = { data: null, error: null };

const FILTERS: Array<[Filter, string]> = [
  ["all", "All posts"],
  ["linkedin", "LinkedIn only"],
  ["youtube", "YouTube only"],
];

function segment<T extends string>(items: Array<[T, string]>, active: T, label: string, pick: (value: T) => void, className: string): HTMLElement {
  const group = el("div", { class: className, role: "group", "aria-label": label });
  for (const [value, text] of items) {
    const b = el("button", { type: "button", class: `sv-seg${value === active ? " is-on" : ""}`, "aria-pressed": value === active ? "true" : "false" }, text);
    b.addEventListener("click", () => pick(value));
    group.appendChild(b);
  }
  return group;
}

function iconButton(icon: SVGElement, label: string, onClick: () => void, disabled = false): HTMLButtonElement {
  const b = el("button", { type: "button", class: "btn btn-quiet btn-icon sv-arrow", "aria-label": label, title: label, disabled });
  b.appendChild(icon);
  b.addEventListener("click", onClick);
  return b;
}

/** The day the phone's Month list shows: the picked one, else today when this month holds it. */
function phoneDay(o: Open): DayKey | null {
  if (o.selected) return o.selected;
  const today = dayKeyOf(Date.now(), o.view.rules.tz);
  return today.slice(0, 7) === o.day.slice(0, 7) ? today : null;
}

function drawChrome(o: Open): void {
  const { parts } = o;
  replaceChildren(parts.tabs, [
    segment<Tab>(
      [
        ["week", "Week"],
        ["month", "Month"],
        ["score", o.phone ? "Score" : "Scorecard"],
        ["comments", commentsLabel()],
      ],
      o.tab,
      "View",
      (tab) => {
        o.tab = tab;
        drawAll(o);
      },
      "sv-tabs",
    ),
  ]);
  // The overdue filter lists late posts from every week, so the week arrows have nothing to step.
  const lateList = o.lateOnly && o.tab === "week";
  const step = (n: number) => {
    o.day = o.tab === "month" ? addMonths(o.day, n) : addDays(o.day, 7 * n);
    if (o.phone && o.tab === "month") o.selected = null;
    drawAll(o);
  };
  const today = el("button", { type: "button", class: "linkish sv-today", title: "Back to this week" }, "Today");
  today.addEventListener("click", () => {
    o.day = dayKeyOf(Date.now(), o.view.rules.tz);
    if (o.phone && o.tab === "month") o.selected = null;
    drawAll(o);
  });
  replaceChildren(
    parts.nav,
    o.tab === "comments"
      ? [el("span", { class: "sv-sub", title: "Comments from both YouTube channels, checked every 15 minutes" }, "Both channels"), o.comments.pills]
      : o.tab === "score"
      ? []
      : [
          iconButton(chevronLeftIcon(), o.tab === "month" ? "Previous month" : "Previous week", () => step(-1), lateList),
          el("span", { class: "sv-range" }, o.tab === "month" ? monthName(o.day) : lateList ? "All overdue" : weekRange(o.day)),
          iconButton(chevronRightIcon(), o.tab === "month" ? "Next month" : "Next week", () => step(1), lateList),
          today,
          overduePill(o),
        ],
  );
  syncTools(o);
}

/** "Comments 3": the tab names how many wait for a reply. */
function commentsLabel(): string {
  const n = latestComments.data ? toReply(latestComments.data) : 0;
  return n ? `Comments ${n}` : "Comments";
}

/** The bar's "N overdue" pill: a toggle that filters the Week list to late posts (null when none are late). */
function overduePill(o: Open): HTMLElement | null {
  const now = Date.now();
  const late =
    o.filter === "all" ? overdueCount(o.view, now) : o.view.slots.filter((slot) => isLate(slot, now) && matches(slot, o.filter)).length;
  if (!late && !o.lateOnly) return null;
  const on = o.lateOnly && o.tab === "week";
  const pill = el(
    "button",
    {
      type: "button",
      class: `sv-overdue${on ? " is-on" : ""}`,
      "aria-pressed": on ? "true" : "false",
      title: on ? "Show the whole week again" : "Show only the late posts, from any week",
    },
    `${late} overdue`,
  );
  pill.addEventListener("click", () => {
    o.lateOnly = !on;
    o.tab = "week";
    drawAll(o);
  });
  return pill;
}

/** The filter button's dot and the menu's ticks, and the gear's state; the controls themselves live on. */
function syncTools(o: Open): void {
  const { button: filterButton, dot, items } = o.filterMenu;
  const on = o.filter !== "all";
  dot.hidden = !on;
  const label = FILTERS.find(([value]) => value === o.filter)?.[1] ?? "";
  filterButton.setAttribute("aria-label", on ? `Filter posts (showing: ${label})` : "Filter posts");
  for (const [value, item] of items) {
    item.setAttribute("aria-checked", value === o.filter ? "true" : "false");
    item.classList.toggle("is-on", value === o.filter);
  }
  o.gear.setAttribute("aria-expanded", o.settingsOpen ? "true" : "false");
}

/** The filter button with its menu, and the gear: built once, so a live read never closes the menu. */
function buildTools(o: Open): void {
  const wrap = el("div", { class: "sv-menu-wrap" });
  const dot = el("span", { class: "sv-filter-dot", "aria-hidden": "true" });
  dot.hidden = true;
  const trigger = el("button", {
    type: "button",
    class: "btn btn-quiet btn-icon sv-tool sv-filter-btn",
    "aria-label": "Filter posts",
    "aria-haspopup": "menu",
    title: "Filter posts: all, LinkedIn only or YouTube only",
  });
  trigger.append(filterIcon(), dot);
  const menu = el("div", { class: "sv-pop sv-filter-menu", role: "menu", "aria-label": "Show posts" });
  wrap.append(trigger, menu);
  const items: Array<[Filter, HTMLButtonElement]> = FILTERS.map(([value, text]) => {
    const item = el("button", { type: "button", class: "sv-menu-item", role: "menuitemradio", "aria-checked": "false" }, el("span", { class: "sv-menu-tick" }, checkIcon()), text);
    item.addEventListener("click", () => {
      o.filter = value;
      o.filterMenu.pop.close(true);
      drawAll(o);
    });
    menu.appendChild(item);
    return [value, item];
  });
  const pop = attachPopover(trigger, menu, () => {
    const checked = items.find(([value]) => value === o.filter)?.[1] ?? items[0][1];
    checked.focus();
  });
  menu.addEventListener("keydown", (event) => {
    const list = items.map(([, item]) => item);
    const at = list.indexOf(document.activeElement as HTMLButtonElement);
    const move = (to: number) => {
      event.preventDefault();
      list[(to + list.length) % list.length].focus();
    };
    if (event.key === "ArrowDown") move(at + 1);
    else if (event.key === "ArrowUp") move(at - 1);
    else if (event.key === "Home") move(0);
    else if (event.key === "End") move(list.length - 1);
  });
  o.filterMenu = { pop, items, button: trigger, dot };
  o.gear = el("button", {
    type: "button",
    class: "btn btn-quiet btn-icon sv-tool sv-settings-btn",
    "aria-label": "Settings",
    "aria-expanded": "false",
    title: "Rules and tools: when posts are planned and which tools are promoted",
  });
  o.gear.appendChild(settingsIcon());
  o.gear.addEventListener("click", () => toggleSettings(o));
  const add = el("button", { type: "button", class: "btn btn-primary sv-tool sv-new-btn", "aria-label": "New post", title: "Plan a post of your own" });
  add.append(plusIcon(16), el("span", { class: "sv-tool-l" }, "New post"));
  add.addEventListener("click", () => newPost(o));
  replaceChildren(o.parts.tools, [add, wrap, o.gear]);
}

function drawLists(o: Open): void {
  const now = Date.now();
  // The cut note stays, since the list can be missing the posts furthest away. The Week shows it at
  // the top of its list pane (the left column, where the queue lives, is hidden there).
  const cut = () => (o.view.truncated ? el("p", { class: "meta sv-cut" }, "The list is cut to fit; the posts furthest away are not shown.") : null);
  replaceChildren(o.parts.queue, [o.tab === "month" ? cut() : null]);
  // The stage never shows the Week list (stageOnly), and building it starts a picture read per row.
  if (o.tab === "week" && !o.stage) {
    replaceChildren(o.parts.list, [
      cut(),
      drawList({
        context: o.context,
        slots: o.view.slots,
        tz: o.view.rules.tz,
        filter: o.filter,
        day: o.day,
        now,
        lateOnly: o.lateOnly,
        openSlot: o.slotId,
        unfolded: o.unfolded,
        onOpen: (slot) => select(o, slot),
        draft: o.newPost,
        onDraft: () => focusComposer(o.parts.editor),
        onFold: (day) => {
          if (o.unfolded.has(day)) o.unfolded.delete(day);
          else o.unfolded.add(day);
          drawAll(o);
        },
      }),
    ]);
  } else {
    replaceChildren(o.parts.list, []);
  }
  // A phone's Month lists the picked day's posts as cards under the grid.
  const day = o.phone && o.tab === "month" ? phoneDay(o) : null;
  if (!day) {
    replaceChildren(o.parts.dayList, o.phone && o.tab === "month" ? [el("p", { class: "meta" }, "Tap a day to see its posts.")] : []);
    return;
  }
  const posts = o.view.slots
    .filter((slot) => matches(slot, o.filter) && dayKeyOf(Date.parse(slot.due), o.view.rules.tz) === day)
    .sort((a, b) => Date.parse(a.due) - Date.parse(b.due));
  const cardOptions = { view: o.view, now, openSlot: o.slotId, onOpen: (slot: SocialSlot) => select(o, slot) };
  replaceChildren(o.parts.dayList, [
    el("div", { class: "sv-ag-head g-day" }, el("span", {}, agendaDay(day)), el("span", { class: "sv-ag-count" }, `${posts.length} ${posts.length === 1 ? "post" : "posts"}`)),
    posts.length ? el("div", { class: "sv-agenda" }, ...posts.map((slot) => agendaCard(slot, cardOptions))) : el("p", { class: "meta" }, "No posts that day."),
  ]);
}

/** Open a post in the Week tab at its week (a click in the Month grid). */
function openInWeek(o: Open, slot: SocialSlot): void {
  o.tab = "week";
  o.lateOnly = false;
  o.day = dayKeyOf(Date.parse(slot.due), o.view.rules.tz);
  drawAll(o);
  select(o, slot);
}

function drawMain(o: Open): void {
  const now = Date.now();
  if (o.tab === "score") {
    replaceChildren(o.parts.main, [drawScorecard(o.view, now, { postLate: (id) => postLate(o, id) })]);
    return;
  }
  if (o.tab === "week") {
    // The Week tab is the list pane (drawLists); the grid is the Month's alone.
    replaceChildren(o.parts.main, []);
    return;
  }
  const grid = drawCalendar({
    mode: "month",
    dots: o.phone,
    view: o.view,
    filter: o.filter,
    day: o.day,
    selected: o.phone ? phoneDay(o) : o.selected,
    openSlot: o.slotId,
    now,
    onDay: (day) => {
      const shown = day.slice(0, 7) === o.day.slice(0, 7);
      o.day = day;
      if (!shown) {
        drawAll(o);
        o.parts.main.querySelector<HTMLElement>(`[data-day="${day}"]`)?.focus();
      }
    },
    onOpenDay: (day) => {
      if (o.phone) {
        // A phone's Month lists the day's posts under the grid; it never guesses one to open.
        o.selected = day;
        if (day.slice(0, 7) === o.day.slice(0, 7)) o.day = day;
        drawAll(o);
        o.parts.main.querySelector<HTMLElement>(`[data-day="${day}"]`)?.focus();
        return;
      }
      // A desktop opens the day's week in the three panes, the day's only post open.
      o.day = day;
      o.selected = day;
      o.tab = "week";
      o.lateOnly = false;
      const posts = o.view.slots.filter((slot) => matches(slot, o.filter) && dayKeyOf(Date.parse(slot.due), o.view.rules.tz) === day);
      drawAll(o);
      if (posts.length === 1) select(o, posts[0]);
      else scrollToDay(o.parts.list, day, false);
    },
    onOpenSlot: (slot) => (o.phone ? select(o, slot) : openInWeek(o, slot)),
  });
  replaceChildren(o.parts.main, [grid]);
}

function drawWarns(o: Open): void {
  const lines = warnings(o.view, Date.now());
  replaceChildren(o.parts.warns, [
    o.note ? notice(o.note, "info") : null,
    o.error ? heldLine(() => o.refresh()) : null,
    ...lines.map((line) => el("p", { class: `social-warn warn-${line.tone}` }, alertTriangleIcon(), line.text)),
  ]);
}

/** "Did you post it?" above the list or the editor; the node is kept while it is the same post. */
function drawBanner(o: Open): void {
  const wanted = activeBanner(o.view);
  const { banner } = o.parts;
  if (!wanted) {
    delete banner.dataset.slot;
    replaceChildren(banner, []);
    return;
  }
  // The same tap keeps its line; a new one on the same post is a new question.
  // While a "Yes, mark posted" for it is still out, the node stays too: its answer is written there.
  if (banner.dataset.slot === wanted.slotId && banner.firstChild && (banner.dataset.at === String(wanted.at) || isBusy(wanted.slotId))) {
    banner.dataset.at = String(wanted.at);
    return;
  }
  const slot = o.view.slots.find((s) => s.id === wanted.slotId);
  banner.dataset.slot = wanted.slotId;
  banner.dataset.at = String(wanted.at);
  replaceChildren(banner, [
    bannerNode({
      context: o.context,
      slotId: wanted.slotId,
      platform: wanted.platform,
      title: slot ? slotTitle(slot) : "",
      refresh: o.refresh,
      open: () => markOpenPosted(o.parts.editor, wanted.slotId),
    }),
  ]);
}

/** Redraw everything a read can change: not the editor, not the Settings fold. */
function drawAll(o: Open): void {
  o.body.toggleAttribute("data-sv-phone", o.phone); // style.css: the phone's rules hang on it
  // A read redraws everything it can change; give the keyboard back to what it was on: a chip or
  // a queue row by its post, a day cell by its day.
  const active = document.activeElement as HTMLElement | null;
  const post = active?.matches(".sv-chip, .sv-lrow, .sv-ac") ? active.dataset.slot : undefined;
  const region = active?.closest<HTMLElement>(".sv-main, .sv-list-pane, .sv-daylist") ?? null;
  const where = region ? [...Object.values(o.parts)].indexOf(region) : -1;
  const dayCell = active?.classList.contains("sv-day") ? active.dataset.day : undefined;
  // The list's own buttons: a day in the strip, or a day's "N skipped" fold.
  const listButton = active?.matches(".sv-strip-day, .sv-fold") ? `.${active.classList[0]}[data-day="${active.dataset.day}"]` : undefined;
  drawChrome(o);
  drawWarns(o);
  drawBanner(o);
  drawMain(o);
  drawLists(o);
  const comments = o.tab === "comments";
  if (comments) o.comments.draw(latestComments.data, latestComments.error, o.phone);
  // On a phone the open editor is a screen of its own: the bar and the list step aside. On a
  // desktop the Week tab is three panes; the Month and the Scorecard use the whole width.
  const shown = o.slotId !== null || o.newPost !== null;
  const editing = o.phone && shown;
  const week = o.tab === "week";
  o.parts.bar.hidden = editing;
  o.parts.warns.hidden = editing || comments;
  o.parts.left.hidden = editing || week || comments;
  o.parts.list.hidden = editing || !week;
  o.parts.editor.hidden = !shown || (o.phone ? !editing : !week);
  o.parts.empty.hidden = o.phone || !week || shown;
  o.parts.settings.hidden = editing || !o.settingsOpen || comments;
  o.parts.commentsPane.hidden = !comments;
  o.parts.tools.hidden = comments;
  o.parts.layout.classList.toggle("is-three", week && !o.phone);
  o.parts.layout.classList.toggle("is-editing", editing);
  if (o.stage) stageOnly(o);
  if (composing(o.parts.editor)) redrawComposer(o.parts.editor);
  if (post && where >= 0) {
    const root = Object.values(o.parts)[where] as HTMLElement;
    [...root.querySelectorAll<HTMLElement>("[data-slot]")].find((n) => n.dataset.slot === post)?.focus();
  } else if (dayCell) {
    o.parts.main.querySelector<HTMLElement>(`[data-day="${dayCell}"]`)?.focus();
  } else if (listButton) {
    o.parts.list.querySelector<HTMLElement>(listButton)?.focus();
  }
}

/** In the stage the tab's left list is the only navigation, so one part shows at a time. */
function stageOnly(o: Open): void {
  const { parts, at } = { parts: o.parts, at: o.at?.at };
  const writing = at === "post" || at === "new";
  parts.bar.hidden = at !== "comments";
  parts.tabs.hidden = true;
  parts.tools.hidden = true;
  parts.warns.hidden = at !== "score";
  parts.list.hidden = true;
  parts.empty.hidden = true;
  parts.left.hidden = at !== "score";
  parts.editor.hidden = !writing;
  parts.commentsPane.hidden = at !== "comments";
  parts.settings.hidden = at !== "settings";
  parts.layout.hidden = at === "settings";
}

/** Run *go* once what is in the editor may go: a post saves its text first, New post is put away as it is. */
function leaveEditor(editor: HTMLElement, go: () => void): void {
  if (composing(editor)) go();
  else leavePost(editor, go);
}

function select(o: Open, slot: { id: string; due: string }): void {
  // The post that is already open: nothing to do (a click must not reload it over your edits).
  if (o.slotId === slot.id && o.parts.editor.dataset.slot === slot.id) return;
  leaveEditor(o.parts.editor, () => openSlot(o, slot));
}

function openSlot(o: Open, slot: { id: string; due: string }): void {
  putAwayComposer(o.parts.editor);
  o.newPost = null;
  o.composer = null;
  o.note = null;
  o.slotId = slot.id;
  if (o.stage) o.at = { at: "post", slotId: slot.id };
  o.parts.editor.hidden = false;
  openPost(o.parts.editor, slot.id, {
    context: o.context,
    view: () => o.view,
    changed: o.refresh,
    ...(o.stage
      ? { pickTopic: () => o.stage?.pickTopic(slot.id), posted: { leadsTo: () => o.stage?.leadsTo(slot.id) ?? "calendar", go: (undo: () => Promise<void>) => o.stage?.posted(slot.id, undo) } }
      : { backLabel: () => (o.tab === "month" ? "Month" : "Week") }),
    deleted: (words, out) => {
      o.slotId = null;
      o.at = null;
      o.parts.editor.hidden = true;
      if (!o.stage) o.note = words;
      drawAll(o);
      if (o.stage) o.stage.deleted(slot.id, words, out);
      else if (out) out();
      void o.refresh(true); // the counts; a read that began before the delete may still hold the post
    },
    closed: () => {
      const id = o.slotId;
      o.slotId = null;
      o.parts.editor.hidden = true;
      if (o.stage) o.at = null;
      drawAll(o);
      if (o.stage) return o.stage.moved(null);
      // Back to the row the user came from, by its post.
      if (id) o.parts.layout.querySelector<HTMLElement>(`[data-slot="${id}"]`)?.focus();
    },
  });
  drawAll(o);
  if (o.phone) o.dialog.node.querySelector<HTMLElement>(".ae-dialog-body")?.scrollTo?.({ top: 0 });
}

/** New post (2026-12-04): the composer takes the editor's panes, on the Week tab. */
function newPost(o: Open, channel?: "ae" | "hc", filter?: PlaceFilter, pick?: string): void {
  if (composing(o.parts.editor)) {
    o.parts.editor.querySelector<HTMLElement>(".sv-nc-topic")?.focus();
    return;
  }
  leaveEditor(o.parts.editor, () => {
    closePost(o.parts.editor);
    o.slotId = null;
    o.tab = "week";
    if (o.stage) o.at = { at: "new", filter };
    o.lateOnly = false;
    o.parts.editor.hidden = false;
    const mine = (o.composer = {});
    openComposer(o.parts.editor, {
      context: o.context,
      channel,
      pick,
      view: () => o.view,
      cards: o.stage ? { filter: () => (o.at?.at === "new" && o.at.filter) || "all", openPost: (slotId) => o.stage?.openPost(slotId) } : undefined,
      backLabel: () => "Week",
      moved: (due, meta) => {
        o.newPost = { due, meta };
        o.day = dayKeyOf(due, o.view.rules.tz);
        drawAll(o);
      },
      saved: async (detail) => {
        putAwayComposer(o.parts.editor); // the post is saved, so nothing of it is kept
        o.newPost = null;
        await o.refresh();
        // During that read another place, post or New post may have been opened; it stays open.
        if (current !== o || o.composer !== mine || (o.stage && o.at?.at !== "new")) return;
        openSlot(o, detail);
        o.stage?.moved(o.at);
      },
      refresh: async (closing) => {
        if (closing) o.newPost = null; // otherwise the dashed row stays for the open composer
        // A read that began before the save, request or cancel may still show the old state.
        await o.refresh(true);
      },
      closed: () => {
        o.newPost = null;
        if (o.stage) o.at = null;
        drawAll(o);
        if (o.stage) return o.stage.moved(null);
        o.parts.tools.querySelector<HTMLElement>(".sv-new-btn")?.focus();
      },
    });
    if (o.phone) o.dialog.node.querySelector<HTMLElement>(".ae-dialog-body")?.scrollTo?.({ top: 0 });
  });
}

/** Post late (Scorecard): the editor opens on the Week tab at that post's week. */
function postLate(o: Open, id: string): void {
  if (o.stage) return o.stage.openPost(id);
  const slot = o.view.slots.find((s) => s.id === id);
  o.tab = "week";
  o.lateOnly = false;
  if (slot) o.day = dayKeyOf(Date.parse(slot.due), o.view.rules.tz);
  drawAll(o);
  select(o, { id, due: slot?.due ?? "" });
}

function toggleSettings(o: Open): void {
  o.settingsOpen = !o.settingsOpen;
  o.parts.settings.hidden = !o.settingsOpen;
  o.gear.setAttribute("aria-expanded", o.settingsOpen ? "true" : "false");
  if (o.settingsOpen) {
    openSettings(o);
  }
}

/** Draw Settings. The read after a save starts after it: one already under way may still hold the old values. */
function openSettings(o: Open): void {
  o.settingsUnsaved = drawSettings(o.parts.settings, o.view, {
    get context() {
      return o.context;
    },
    changed: () => o.refresh(true),
  });
}

/**
 * Open the full view over the Admin Center, returning focus to *opener* when it closes. Opening
 * it again while it is open just brings the open one back and reads the card. *slotId* opens the
 * editor on that post (the compact card's Open on a post with no draft); *tab* opens that tab
 * (the Comments tile opens "comments").
 */
export function openSocialView(
  context: ExtensionContext,
  view: SocialView,
  opener: HTMLElement | null,
  refresh: (fresh?: boolean) => Promise<void>,
  slotId?: string,
  tab?: Tab,
  stage?: StageHooks,
): void {
  void probeShare(context); // does the browser have a share sheet? cached for the Share taps
  if (current?.stage && stage) {
    // The Admin Center drew its tabs again: the open view, with what is typed in it, moves to the new stage.
    current.stage = stage;
    stage.into.replaceChildren(current.body);
    return;
  }
  // The pop-up and the stage never hold the view at the same time.
  if (stage) closeSocialView();
  if (stage && parked) {
    const o = parked;
    parked = null;
    Object.assign(o, { context, refresh, view, stage, error: latestError });
    stage.into.replaceChildren(o.body);
    current = o;
    start(o);
    drawAll(o);
    return;
  }
  if (current) {
    void refresh();
    if (tab && current.tab !== tab) {
      current.tab = tab;
      drawAll(current);
    }
    if (slotId) select(current, { id: slotId, due: "" });
    return;
  }
  const parts = {
    bar: el("div", { class: "sv-bar" }),
    tabs: el("div", { class: "sv-tabs-wrap" }),
    tools: el("div", { class: "sv-tools" }),
    nav: el("div", { class: "sv-nav" }),
    warns: el("div", { class: "social-warns sv-warns" }),
    banner: el("div", { class: "sv-banner-wrap", "aria-live": "polite" }),
    main: el("div", { class: "sv-main" }),
    list: el("div", { class: "sv-list-pane" }),
    empty: el("div", { class: "sv-pane-empty" }, el("p", { class: "meta" }, "Pick a post from the list to open it here.")),
    queue: el("div", { class: "sv-queue" }),
    dayList: el("div", { class: "sv-daylist" }),
    editor: el("div", { class: "sv-editor", "aria-label": "Post editor" }),
    settings: el("div", { class: "sv-settings" }),
    status: el("div", { class: "sv-status" }),
    commentsPane: el("div", { class: "sv-comments" }),
  };
  parts.editor.hidden = true;
  parts.commentsPane.hidden = true;
  parts.settings.hidden = true;
  parts.bar.append(el("div", { class: "sv-bar-top" }, parts.tabs, parts.tools), parts.nav);
  const left = el("div", { class: "sv-left" }, parts.main, parts.dayList, parts.queue);
  const layout = el("div", { class: "sv-layout" }, parts.list, left, parts.empty, parts.editor, parts.commentsPane);
  const body = el("div", { class: "sv-body" }, parts.bar, parts.settings, parts.warns, parts.banner, layout);
  // While New post saves, a click anywhere else in the view (a list row, New post, the tabs, the
  // week arrows) does nothing: it would take the composer down and lose the save's ending.
  body.addEventListener(
    "click",
    (event) => {
      if (!composerBusy(parts.editor) || parts.editor.contains(event.target as Node)) return;
      event.preventDefault();
      event.stopImmediatePropagation();
    },
    true,
  );
  const takeDown = (): void => {
    const o = current;
    current = null;
    for (const stop of o?.stop ?? []) stop();
    if (o) putAwayComposer(o.parts.editor);
    // The pop-up's X, Escape and backdrop too: the open post's text goes out and its listeners stop.
    if (o) closePost(o.parts.editor);
    if (o?.stage) {
      Object.assign(o, { stop: [], at: null, slotId: null, newPost: null, composer: null, told: false, tab: "week" });
      parked = o;
    }
    // The compact card shows "Did you post it?" while the view is closed.
    announceBanner();
  };
  if (stage) {
    body.classList.add("is-stage");
    stage.into.replaceChildren(body);
  }
  const dialog = stage ? { node: body, closeButton: el("button", {}), close: () => {
    body.remove();
    takeDown();
  } } : openDialog({
    title: "Social",
    body,
    opener,
    id: "social-view",
    closeLabel: "Close the Social view",
    className: "sv-dialog-card",
    // A New post that is saving keeps the view open (Close, Escape, the backdrop).
    canClose: () => !composerBusy(parts.editor),
    onClose: takeDown,
  });
  const o = {
    dialog,
    context,
    refresh,
    view,
    error: latestError,
    tab: tab ?? "week",
    filter: "all",
    day: dayKeyOf(Date.now(), view.rules.tz),
    selected: null,
    slotId: null,
    newPost: null,
    note: null,
    lateOnly: false,
    unfolded: new Set<DayKey>(),
    settingsOpen: false,
    phone: isPhone(body),
    stage: stage ?? null,
    at: null,
    body,
    told: false,
    composer: null,
    settingsUnsaved: null,
    stop: [],
    parts: { ...parts, left, layout },
  } as unknown as Open;
  buildTools(o);
  o.comments = commentsPane({
    // Read from the view each time: a parked view gets the newest ones when a stage takes it up.
    get context() {
      return o.context;
    },
    refresh: (fresh) => o.refresh(fresh),
    channelName: (channel) => o.view.channel_names?.[channel] ?? CHANNEL_FULL_NAMES[channel] ?? channel.toUpperCase(),
    tz: () => o.view.rules.tz,
  });
  parts.commentsPane.appendChild(o.comments.node);
  current = o;
  start(o);
  drawAll(o);
  if (slotId) select(o, { id: slotId, due: "" });
}

/** The listeners of an open view; closing it stops them. */
function start(o: Open): void {
  if (o.stage) {
    o.stop.push(watchStage(o.body, o.stage.into));
    o.phone = isPhone(o.body);
  }
  o.stop.push(
    watchPhone((phone) => {
      o.phone = phone;
      drawAll(o);
    }, o.body),
    onBannerChange(() => drawBanner(o)),
  );
}

/** Keep *body*'s phone layout on the stage's own width; 0 px is a hidden stage and changes nothing. */
function watchStage(body: HTMLElement, into: HTMLElement): () => void {
  const set = (width: number): void => {
    const next = width && width <= PHONE_MAX ? "phone" : "desk";
    if ((!width && body.dataset.svStage) || body.dataset.svStage === next) return;
    body.dataset.svStage = next;
    body.dispatchEvent(new CustomEvent(STAGE_EVENT));
  };
  set(into.clientWidth);
  if (typeof ResizeObserver === "undefined") return () => undefined;
  const observer = new ResizeObserver(() => set(body.clientWidth));
  observer.observe(body);
  return () => observer.disconnect();
}

/** What the stage shows of this view, or null (no view in the stage, or another place is open). */
export const stageAt = (): StageAt | null => current?.stage ? current.at : null;
export const stageReady = (): boolean => !!current?.stage;
/** New post is saving or sending its picture: nothing may take it down. */
export const stageBusy = (): boolean => !!current?.stage && composerBusy(current.parts.editor);

/**
 * Run *proceed* once the stage's open post or New post may go: a post saves its text first, New post is put away with
 * everything in it, never while New post saves.
 */
export function leaveStage(proceed: () => void): void {
  const o = current;
  if (!o?.stage || (o.at?.at !== "post" && o.at?.at !== "new")) return proceed();
  const { editor } = o.parts;
  if (composerBusy(editor)) return;
  leaveEditor(editor, () => {
    if (composing(editor)) putAwayComposer(editor);
    else closePost(editor);
    o.slotId = null;
    o.newPost = null;
    o.at = null;
    proceed();
    if (current === o) tellBanner(o);
  });
  const asked = editor.querySelector<HTMLElement>(".sv-ed-guard");
  asked?.scrollIntoView?.({ block: "nearest" });
  asked?.querySelector<HTMLElement>("button:last-of-type")?.focus({ preventScroll: true });
}

/** "Did you post it?" shows in the left list while the stage shows none of this view, and here while it does. */
function tellBanner(o: Open): void {
  if (o.told === (o.at !== null)) return;
  o.told = o.at !== null;
  announceBanner();
}

/** Show *at* in the stage; call leaveStage first. null: the tab shows a place of its own. */
export function showStage(at: StageAt | null): void {
  const o = current;
  if (!o?.stage) return;
  o.at = at;
  if (at?.at === "post") openSlot(o, { id: at.slotId, due: "" });
  else if (at?.at === "new") newPost(o, at.channel, at.filter, at.pick);
  else {
    if (at?.at === "comments" || at?.at === "score") o.tab = at.at;
    // Drawn from the newest read, except over unsaved typing, or after a failed read (its values may be older than a save).
    if (at?.at === "settings" && (!o.settingsUnsaved || (!o.settingsUnsaved() && !o.error))) openSettings(o);
    drawAll(o);
    if (at?.at === "comments" && at.id) o.comments.mark(at.id);
  }
  tellBanner(o);
}

/** The Both, AE, HC switch while New post is open: its cards follow, and its page unless it was chosen by hand;
 *  what is typed stays. */
export function filterNewPost(filter: PlaceFilter): void {
  const o = current;
  if (o?.at?.at !== "new") return;
  o.at = { ...o.at, filter };
  if (filter !== "all") followChannel(o.parts.editor, filter);
  redrawComposer(o.parts.editor);
}

/** The card read again: redraw the open view from it (not the editor or the Settings fold). */
export function pushSocialView(view: SocialView | null, error: unknown): void {
  latestError = error;
  if (!current || !view) return;
  current.view = view;
  current.error = error;
  drawAll(current);
}

/** The card read the comments again: keep them for the tab (the card's pushSocialView, right
 *  after, redraws the open view with them). */
export function pushSocialComments(data: SocialComments | null, error: unknown): void {
  latestComments = { data: data ?? latestComments.data, error };
}

/** Close the view, if open (the card going away closes it). */
export function closeSocialView(): void {
  const o = current;
  if (!o) return;
  putAwayComposer(o.parts.editor);
  o.dialog.close();
}

/** The Social tab went away: close the view it drew in *into*, unless a new tab's stage took it over. What was
 *  typed is kept: a post or New post as when the pop-up closes, everything else in the parked view. */
export function closeStage(into: HTMLElement): void {
  if (current?.stage?.into === into) closeSocialView();
}

/** The view is on screen: the pop-up, or a part of it in the stage. */
export const socialViewOpen = (): boolean => current !== null && (!current.stage || current.at !== null);
