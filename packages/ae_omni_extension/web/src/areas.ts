// Areas that register themselves: one object holds everything the shared code needs from a tab of its own, so no
// shared file names it. Only type imports here: every module with a table may import this one, in any order.

import type { ExtensionContext } from "@omnigent/extension-sdk";
import type { AttentionItem } from "./api";

export interface AreaKind {
  /** The item kind the server sends, also the key of its group. */
  kind: string;
  /** The group's line in Needs you. */
  name: string;
  /** The status word of a row of this kind. */
  status: string;
}

export interface AreaTab {
  /** Show *item* on the tab. */
  open: (item?: AttentionItem) => void;
  stop: () => void;
}

export interface Area {
  /** The id of its tab, its card and its one Needs you source. */
  id: string;
  /** The tab's and the source's words. */
  label: string;
  /** The area id its tab comes before. */
  before: string;
  /** The source it comes before in the list's order; at the end when absent. */
  sourceBefore?: string;
  /** Rail, chips, Overview band and urgent heading. */
  icon: () => SVGElement;
  /** Its card's row on Services. */
  cardIcon: () => SVGElement;
  /** Its band's name on Services. */
  areaIcon: () => SVGElement;
  kinds: readonly AreaKind[];
  /** What its row on Services says it is doing: it has no tile. */
  servicesLine: string;
  /** What its chip says under its name: it has no tile. */
  quietLine: string;
  /** Read what the viewer left open; awaited before the first layout. */
  loadPrefs: (context: ExtensionContext) => Promise<void>;
  mountTab: (host: HTMLElement, options: { context: ExtensionContext }) => AreaTab;
  /** The cells of its Overview band, and how many of *items* they stand for. *open* is null with no tab. */
  bandCells: (items: AttentionItem[], open: ((item: AttentionItem) => void) | null) => { cells: HTMLElement[]; covered: number };
  /** An extra class of its band's cells. */
  bandClass: string;
}

const areas: Area[] = [];
const listeners: Array<(area: Area) => void> = [];

/** Add an area once; every shared table takes it in at once. */
export function registerArea(area: Area): void {
  if (areaById(area.id)) return;
  areas.push(area);
  for (const listener of listeners) listener(area);
}

/** Run *listener* for every area, those registered already and those still to come. */
export function onArea(listener: (area: Area) => void): void {
  listeners.push(listener);
  areas.forEach(listener);
}

export const areaById = (id: string): Area | undefined => areas.find((area) => area.id === id);
export const registeredAreas = (): readonly Area[] => areas;

/** Put *value* before the first entry *at* matches, else at the end. */
export function insertBefore<T>(list: T[], value: T, at: (entry: T) => boolean): void {
  const index = list.findIndex(at);
  list.splice(index < 0 ? list.length : index, 0, value);
}
