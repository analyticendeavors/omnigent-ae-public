// The Social tab's Posts place (2026-12-21): the four week calendar of posts, streams and Shorts, with the
// "nothing scheduled" warning and this week's count above it. On a phone it is an agenda from today.

import { el } from "../dom";
import { checkIcon, chevronLeftIcon, chevronRightIcon, plusIcon, socialIcon } from "../icons";
import { heldLine } from "../socialComments";
import { DASH } from "../socialSummary";
import { warnings } from "../socialWords";
import { agendaDay, type CalItem, calendarItems, dateOf, dayNumber, type Filter, type Gap, gapsAhead, matchesChannel, rangeText, type Sources, todayKey, weeksFrom } from "./model";
import { channelSwitch } from "./rail";

/** Chips a day shows before "+N more". */
export const DAY_MAX = 4;

export interface CalendarState {
  sources: Sources;
  now: number;
  filter: Filter;
  agenda: boolean;
  /** One pane at a time: the list is hidden, so the head shows its channel switch. */
  onePane: boolean;
  /** The posts' last read failed: the count shows a dash, never an old number. */
  scoreFailed: boolean;
  /** Said in place of the days (still reading, or nothing set up). */
  note: string | null;
  openId: string | null;
  /** New post can open (the posts were read once). */
  canPost: boolean;
  /** A read failed but its last answer is on screen: Retry reads again. Null when nothing is held. */
  heldRetry?: (() => Promise<void>) | null;
}

export interface CalendarHooks {
  open: (item: CalItem, opener: HTMLElement) => void;
  fillGap: (gap: Gap, opener: HTMLElement) => void;
  setFilter: (filter: Filter) => void;
}

export interface Calendar {
  draw: (state: CalendarState) => void;
  /** Open the fold that hides *node*, and keep it open across draws. */
  reveal: (node: HTMLElement) => void;
}

const ICON = { post: "linkedin", community: "youtube", public: "youtube", stream: "streams", short: "shorts" } as const;

export function createCalendar(root: HTMLElement, hooks: CalendarHooks): Calendar {
  let offset = 0;
  let last: CalendarState | null = null;
  const expanded = new Set<string>();
  /** The agenda's "Earlier this week" fold stays as the person left it across draws. */
  let earlierOpen = false;

  const again = (focus?: string): void => {
    if (last) draw(last);
    if (focus) root.querySelector<HTMLElement>(`[data-open="${CSS.escape(focus)}"]`)?.focus({ preventScroll: true });
  };

  const gapsNode = el("div", { class: "st-gaps" });
  const range = el("h2", { class: "st-range", tabindex: "-1", "data-stage-title": "" });
  const nav = (icon: SVGElement, by: number, id: string): HTMLButtonElement => {
    const b = el("button", { type: "button", class: "btn btn-quiet btn-icon st-nav", "data-open": id }, icon);
    b.addEventListener("click", () => {
      offset += by;
      again();
    });
    return b;
  };
  const prev = nav(chevronLeftIcon(), -4, "cal:prev");
  const next = nav(chevronRightIcon(), 4, "cal:next");
  const today = el("button", { type: "button", class: "btn btn-quiet st-today" }, "Today");
  today.addEventListener("click", () => {
    offset = 0;
    again();
    range.focus({ preventScroll: true });
  });
  const week = el("span", { class: "st-weekn" });
  const channels = el("div", { class: "st-cal-ch", hidden: true });
  const grid = el("div", { class: "st-grid" });
  const cut = el("p", { class: "st-cal-cut", hidden: true });
  root.classList.add("st-cal");
  root.replaceChildren(gapsNode, el("div", { class: "st-cal-h" }, range, prev, next, today, channels, week), grid, cut);

  const chip = (item: CalItem, s: CalendarState): HTMLElement => {
    const b = el(
      "button",
      {
        type: "button",
        class: `st-chip kind-${item.kind} tone-${item.tone}${item.state === "skipped" ? " is-skipped" : ""}`,
        title: item.full,
        "aria-label": `${item.full}. Open`,
        "aria-current": s.openId === item.id ? "true" : undefined,
        "data-open": item.id,
      },
      socialIcon(ICON[item.kind], 15),
      el("span", { class: "st-chip-t" }, item.title),
      item.state === "posted" ? checkIcon() : null,
      s.agenda && item.kind !== "stream" ? el("span", { class: "st-chip-s" }, item.state) : null,
    );
    b.addEventListener("click", () => hooks.open(item, b));
    return b;
  };

  function drawGrid(items: CalItem[], s: CalendarState, now: string): void {
    const byDay = new Map<string, CalItem[]>();
    for (const item of items) byDay.set(item.day, [...(byDay.get(item.day) ?? []), item]);
    const weeks = weeksFrom(now, offset);
    // A Saturday or Sunday with an item in these weeks gets a weekday's width, in the head and in every week alike.
    for (const [d, name] of [[5, "has-sat"], [6, "has-sun"]] as const) grid.classList.toggle(name, weeks.some((wk) => byDay.has(wk.days[d]!)));
    const rows = weeks.map((wk, w) =>
      el(
        "div",
        { class: "st-week", role: "row" },
        ...wk.days.map((day, d) => {
          const list = byDay.get(day) ?? [];
          const open = expanded.has(day);
          const shown = open || list.length <= DAY_MAX ? list : list.slice(0, DAY_MAX - 1);
          let more: HTMLElement | null = null;
          if (list.length > DAY_MAX) {
            more = el("button", { type: "button", class: "st-day-more", "data-open": `day:${day}`, "aria-expanded": String(open) }, open ? "Show fewer" : `+${list.length - shown.length} more`);
            more.addEventListener("click", () => {
              if (open) expanded.delete(day);
              else expanded.add(day);
              again(`day:${day}`);
            });
          }
          return el(
            "div",
            { class: `st-day${day === now ? " is-today" : ""}${day < now ? " is-past" : ""}${d > 4 ? " is-weekend" : ""}`, role: "gridcell", "aria-label": agendaDay(day) },
            el("div", { class: "st-day-h" }, el("span", {}, dayNumber(day, w === 0 && d === 0)), day === now ? el("span", {}, "Today") : null),
            ...shown.map((item) => chip(item, s)),
            more,
          );
        }),
      ),
    );
    grid.setAttribute("role", "grid");
    grid.setAttribute("aria-label", "Four week calendar");
    grid.replaceChildren(el("div", { class: "st-dow", role: "row" }, ...["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"].map((d) => el("span", { role: "columnheader" }, d))), ...rows);
  }

  function drawAgenda(items: CalItem[], s: CalendarState, now: string): void {
    const weeks = weeksFrom(now, offset);
    const first = weeks[0]!.start;
    const from = offset === 0 ? now : first;
    const end = weeks[weeks.length - 1]!.days[6]!;
    const shown = items.filter((i) => i.day >= first && i.day <= end);
    const days = [...new Set(shown.map((i) => i.day))].sort();
    const heading = (day: string): HTMLElement => el("h3", { class: `st-ag-h${day === now ? " is-today" : ""}` }, day === now ? `Today, ${agendaDay(day)}` : agendaDay(day));
    const group = (day: string): HTMLElement => el("div", { class: "st-ag-day" }, heading(day), ...shown.filter((i) => i.day === day).map((i) => chip(i, s)));
    const nodes: Node[] = [];
    const earlier = days.filter((d) => d < from);
    if (earlier.length) {
      const count = shown.filter((i) => i.day < from).length;
      const fold = el(
        "details",
        { class: "st-ag-earlier", open: earlierOpen },
        el("summary", {}, el("b", {}, "Earlier this week"), el("span", { class: "st-muted" }, `${count} ${count === 1 ? "item" : "items"}`)),
        ...earlier.map(group),
      );
      fold.addEventListener("toggle", () => {
        earlierOpen = (fold as HTMLDetailsElement).open;
      });
      nodes.push(fold);
    }
    if (offset === 0 && !days.includes(now)) nodes.push(el("div", { class: "st-ag-day" }, heading(now), el("p", { class: "st-muted st-ag-none" }, "Nothing scheduled")));
    nodes.push(...days.filter((d) => d >= from).map(group));
    if (!nodes.length) nodes.push(el("p", { class: "st-muted st-ag-none" }, "Nothing in these weeks."));
    grid.removeAttribute("role");
    grid.removeAttribute("aria-label");
    grid.replaceChildren(...nodes);
  }

  function drawGaps(s: CalendarState, now: string): void {
    const view = s.sources.view;
    const gaps = gapsAhead(s.sources, now, s.filter).map((gap) => {
      const fill = el("button", { type: "button", class: "btn st-fill", "data-open": `gap:${gap.channel}`, disabled: !s.canPost }, plusIcon(), "Fill the gap");
      fill.addEventListener("click", () => hooks.fillGap(gap, fill));
      return el("div", { class: "st-gapw", role: "status", title: gap.title }, el("b", {}, gap.text), fill);
    });
    // A channel read that failed or is old, as the Social card says it; the gaps have their own line above.
    const quiet = view
      ? warnings({ ...view, gaps: Object.fromEntries(Object.entries(view.gaps).map(([id, gap]) => [id, { ...gap, upload_gap: false }])) }, s.now)
      : [];
    gapsNode.replaceChildren(...gaps, ...quiet.map((w) => el("p", { class: `st-readw is-${w.tone}` }, w.text)));
  }

  /** What the days leave out: the server sends finished posts from last Monday on, and fewer when the list is long. */
  function drawCut(s: CalendarState, now: string): void {
    const oldest = weeksFrom(now, -1)[0]!.start;
    const lines = [
      weeksFrom(now, offset)[0]!.start < oldest ? `Finished posts before ${dateOf(oldest)} are not listed here. Stats counts them.` : "",
      s.sources.view?.truncated ? "The list is cut to fit: some finished posts are not shown." : "",
    ].filter(Boolean);
    cut.hidden = !!s.note || !s.sources.view || !lines.length;
    cut.textContent = lines.join(" ");
  }

  function draw(s: CalendarState): void {
    last = s;
    const now = todayKey(s.sources, s.now);
    const from = s.agenda ? "weeks" : "four weeks";
    drawGaps(s, now);
    if (s.heldRetry) {
      // The list says this too; CSS shows the calendar's copy only where the list is hidden (one pane).
      const held = heldLine(s.heldRetry);
      held.classList.add("st-cal-held");
      held.querySelector("button")?.setAttribute("data-open", "retry:calendar");
      gapsNode.prepend(held);
    }
    range.textContent = rangeText(weeksFrom(now, offset));
    for (const [b, label] of [[prev, `Previous ${from}`], [next, `Next ${from}`]] as const) {
      b.setAttribute("aria-label", label);
      b.title = label;
    }
    today.hidden = offset === 0;
    channels.hidden = !s.onePane;
    channels.replaceChildren(...(s.onePane ? [channelSwitch(s.filter, hooks.setFilter)] : []));
    const score = s.sources.view?.score;
    week.replaceChildren(
      ...(score && !s.scoreFailed
        ? ["This week ", el("b", {}, String(score.week_posted)), ` LinkedIn ${score.week_posted === 1 ? "post" : "posts"}, target ${score.week_target}`]
        : s.scoreFailed
          ? ["This week ", el("b", {}, DASH), " LinkedIn posts"]
          : ["Reading the posts..."]),
    );
    week.title = s.scoreFailed ? "The posts could not be read, so the count is not shown" : "";
    const items = calendarItems(s.sources, s.now).filter((i) => matchesChannel(i, s.filter));
    if (s.note) grid.replaceChildren(el("p", { class: "st-cal-note", role: "status" }, s.note));
    else if (s.agenda) drawAgenda(items, s, now);
    else drawGrid(items, s, now);
    drawCut(s, now);
  }

  return {
    draw,
    reveal: (node) => {
      const fold = node.closest("details");
      if (!fold) return;
      fold.open = true;
      earlierOpen = true;
    },
  };
}
