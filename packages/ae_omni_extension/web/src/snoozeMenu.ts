// The one snooze list every Needs you surface draws (2026-12-15, the q1-A and q2-A mockups): the closed row's
// clock menu, the opened row's Snooze dropdown and group, and the bulk bar's Snooze. Each row is the label on the
// left and its time muted on the right, dividers between today, the later presets and Pick a date; Pick a date
// opens a Date and a Time input whose confirm button names the instant it will send. snoozeChoices.ts decides
// which rows show; the server decides the instant (only `pick` sends one, as `at`).

import type { SnoozeUntil } from "./api";
import { getAttention } from "./attentionStore";
import { el } from "./dom";
import { calendarEventIcon, chevronRightIcon } from "./icons";
import { addDays } from "./calendar";
import { homeZone, pickInstant, snoozeOptions, todayKey } from "./snoozeChoices";

/** The home clock's zone: the answer's `home_tz`, else the browser's zone (an older server sends none). */
export const homeTz = (): string => homeZone(getAttention().data?.home_tz);

/** What pressing a row does: the choice id, with `at` for Pick a date. */
export type SnoozeAct = (choice: SnoozeUntil) => void;

let panels = 0;

/**
 * What was typed in a Pick a date panel, by item id (or "bulk"), so a redraw (a data refresh, a selection change)
 * shows the same open panel with the same Date and Time instead of a fresh one. Cleared by a successful snooze, by
 * Escape in the panel, and when the item leaves the list.
 */
interface Draft {
  open: boolean;
  date: string;
  time: string;
}
const drafts = new Map<string, Draft>();

/** Forget one draft (after a successful snooze). */
export const clearSnoozeDraft = (key: string): void => void drafts.delete(key);

/** Forget the drafts of items that are no longer in the list; the bulk bar's draft stays. */
export function pruneSnoozeDrafts(liveIds: Iterable<string>): void {
  const live = new Set(liveIds);
  for (const key of [...drafts.keys()]) if (key !== "bulk" && !live.has(key)) drafts.delete(key);
}

const draftOf = (key: string | undefined): Draft | undefined => (key ? drafts.get(key) : undefined);
const writeDraft = (key: string | undefined, patch: Partial<Draft>, base: Draft): void => {
  if (key) drafts.set(key, { ...(drafts.get(key) ?? base), ...patch });
};

/**
 * The Pick a date panel: a labelled Date input (from today on the home clock), a Time input (9:00 by default) and a
 * confirm button whose words are the instant itself ("Snooze to Thu Dec 31, 9:00 AM"). Enter in either input
 * confirms. Hidden until its Pick a date button opens it.
 */
export function pickPanel(act: SnoozeAct, now = Date.now(), tz = homeTz(), key?: string): HTMLElement {
  const id = `snz-pick-${++panels}`;
  const fresh: Draft = { open: false, date: addDays(todayKey(now, tz), 1), time: "09:00" };
  const kept = draftOf(key) ?? fresh;
  const date = el("input", {
    type: "date",
    class: "snz-in",
    min: todayKey(now, tz),
    value: kept.date,
    "aria-label": "Snooze until date",
    title: "Snooze until this date",
  });
  const time = el("input", { type: "time", class: "snz-in", "aria-label": "Snooze until time", title: "Back at this time, home clock", value: kept.time });
  const go = el("button", { type: "button", class: "btn snz-go" });
  const chosen = (): ReturnType<typeof pickInstant> => pickInstant(date.value, time.value, tz);
  const paint = (): void => {
    const out = chosen();
    if ("error" in out) {
      go.replaceChildren(el("span", {}, out.error));
      go.disabled = true;
      go.title = out.error;
    } else {
      go.replaceChildren(el("span", {}, `Snooze to ${out.label}`), chevronRightIcon(14));
      go.disabled = false;
      go.title = `Snooze until ${out.label}. It comes back sooner if it gets worse.`;
    }
  };
  const confirm = (): void => {
    const out = chosen();
    if ("iso" in out) act({ until: "pick", at: out.iso });
  };
  go.addEventListener("click", confirm);
  for (const input of [date, time]) {
    const keep = (): void => {
      paint();
      writeDraft(key, { date: date.value, time: time.value }, fresh);
    };
    input.addEventListener("input", keep);
    input.addEventListener("change", keep);
    input.addEventListener("keydown", (event) => {
      if (event.key === "Escape") {
        // Escape throws the draft away; the menu (if any) closes by its own handler.
        clearSnoozeDraft(key ?? "");
        date.value = fresh.date;
        time.value = fresh.time;
        paint();
        root.hidden = true;
        root.dispatchEvent(new Event("snz-reset"));
        return;
      }
      if (event.key !== "Enter") return;
      event.preventDefault();
      confirm();
    });
  }
  paint();
  const root = el(
    "div",
    { class: "snz-pick", id, role: "group", "aria-label": "Pick a date and time", hidden: !kept.open },
    el("label", { class: "snz-field" }, el("span", {}, "Date"), date),
    el("label", { class: "snz-field" }, el("span", {}, "Time"), time),
    go,
  );
  return root;
}

/**
 * The list's buttons for *name* (an item's title, or "3 selected"), and the Pick a date panel. Each button is the
 * label and a muted time; `data-sep` marks the row a divider goes above (rowMenu draws it), and the Pick a date
 * button keeps the menu open (`data-keep`) and opens the panel, moving focus to the Date input.
 */
export function snoozeList(
  name: string,
  act: SnoozeAct,
  focusKey?: string,
  now = Date.now(),
  key?: string,
): { items: HTMLButtonElement[]; panel: HTMLElement; refresh: () => HTMLButtonElement[] } {
  const tz = homeTz();
  const panel = pickPanel(act, now, tz, key);
  const fresh: Draft = { open: false, date: "", time: "" };
  const buttons = (at: number): HTMLButtonElement[] =>
    snoozeOptions(at, tz).map((row) => {
      const b = el(
        "button",
        { type: "button", class: "snz-mi", title: row.title, "aria-label": row.hint ? `Snooze ${name} until ${row.label.replace(/\.+$/, "")}, ${row.hint}` : `Snooze ${name}: pick a date` },
        el("span", { class: "snz-l" }, row.label),
        el("span", { class: "snz-t" }, row.hint ? row.hint : calendarEventIcon()),
      );
      b.dataset.choice = row.id;
      if (focusKey) b.dataset.focus = `${focusKey}:${row.id}`;
      if (row.sepBefore) b.dataset.sep = "1";
      if (row.id === "pick") {
        b.dataset.keep = "1";
        b.setAttribute("aria-expanded", String(!panel.hidden));
        b.setAttribute("aria-controls", panel.id);
        b.addEventListener("click", () => {
          panel.hidden = !panel.hidden;
          b.setAttribute("aria-expanded", String(!panel.hidden));
          const input = panel.querySelectorAll("input");
          writeDraft(key, { open: !panel.hidden, date: input[0]?.value ?? "", time: input[1]?.value ?? "" }, fresh);
          if (!panel.hidden) panel.querySelector<HTMLInputElement>("input")?.focus();
        });
        panel.addEventListener("snz-reset", () => b.setAttribute("aria-expanded", "false"));
      } else {
        b.addEventListener("click", () => act({ until: row.id }));
      }
      return b;
    });
  return { items: buttons(now), panel, refresh: () => buttons(Date.now()) };
}

/** The list's buttons with their dividers, for a surface that is not a rowMenu (the bulk bar's Snooze). */
export function withDividers(items: HTMLButtonElement[]): HTMLElement[] {
  return items.flatMap((item) => (item.dataset.sep ? [el("div", { class: "menu-sep", role: "separator" }), item] : [item]));
}
