// The streams schedule's rows (2026-12-21, the voted streams screen): one quiet line per stream with its channel,
// day, guest, seven step squares and one word at the end. The open tasks' names are the word's tooltip and the
// open stream's own list, so a row never has to cut them. Past and skipped streams wait under one line at the end.

import { el } from "../dom";
import { chevronRightIcon } from "../icons";
import { guestCell, isPast, rowWord, sevenSteps, shortDate, type Slot, squareClass, stepName } from "./model";

export const chan = (slot: Pick<Slot, "channel">): HTMLElement => (slot.channel === "ae" ? el("span", { class: "st-ch st-ch-ae" }, "AE") : el("span", { class: "st-ch st-ch-hc" }, "HC"));

export interface RowOptions {
  selected: boolean;
  /** The id of the open stream's panel, when it is on screen. */
  controls?: string;
  open(): void;
}

export function rowNode(slot: Slot, options: RowOptions): HTMLElement {
  const guest = guestCell(slot);
  const word = rowWord(slot);
  const row = el(
    "button",
    {
      type: "button",
      class: `ls-row${options.selected ? " is-sel" : ""}${isPast(slot) ? " is-past" : ""}`,
      "data-key": slot.key,
      "data-fk": `row:${slot.key}`,
      "aria-current": options.selected ? "true" : undefined,
      "aria-controls": options.controls,
    },
    chan(slot),
    el("b", { class: "ls-day" }, shortDate(slot.date)),
    el("span", { class: `ls-g${guest.tone ? ` is-${guest.tone}` : ""}`, title: guest.full }, guest.text),
    el(
      "span",
      { class: "ls-steps" },
      ...sevenSteps(slot.steps).map((step) => {
        const name = stepName(step);
        const tone = squareClass(step.status);
        return el("i", { class: `ls-st${tone ? ` is-${tone}` : ""}`, role: "img", "aria-label": name, title: name });
      }),
    ),
    el("span", { class: `ls-w is-${word.tone}`, title: slot.next || undefined }, word.text),
  );
  row.addEventListener("click", () => options.open());
  return row;
}

/** "4 past or skipped", which opens those rows in place. */
export function foldNode(count: number, open: boolean, controls: string, toggle: () => void): HTMLElement {
  const node = el(
    "button",
    { type: "button", class: "ls-fold", "aria-expanded": String(open), "aria-controls": controls, "data-fk": "fold" },
    chevronRightIcon(16),
    `${count} past or skipped`,
  );
  node.addEventListener("click", toggle);
  return node;
}
