// The item a link asks for (2027-01-01): `?open=<id>` on the Admin Center's address, which the owner's task
// links carry. The host hands the id over (`navigation.onOpen`, a core patch) and the shell's own openers open it.
//
// An id is a Needs you row's id ("streams:<key>", "shorts:<video>", "videos:blog"), or "social" for the Social
// tab, or "needs" for Needs you. A reminder's own ids for a stream ("guest:<key>", "task:<key>:<task>") mean that
// stream's row. A row that has left opens its tab and nothing else, over a Shorts review left open there;
// anything that is neither a word nor a row id of a known source does nothing.
//
// The page fills in piece by piece, so this looks again every WAIT_STEP_MS until what it needs is there: the tabs,
// the first Needs you read, then the tab's own data. A press or a key meanwhile ends it: the person went on.

import type { AttentionItem, AttentionSource } from "./api";
import { getActivity } from "./activityStore";
import { attentionView } from "./attentionView";
import { getAttention } from "./attentionStore";
import { AREA_OF } from "./needsModel";
import { getSummary } from "./socialSummary";
import type { DomainId } from "./tiles";

export const WAIT_STEP_MS = 100;
/** How long the tab's own data is waited for, from the Needs you read on: a card that is off never reports. */
export const WAIT_DATA_MS = 10_000;

export interface OpenTargetHooks {
  /** The tabs are drawn for real (not the first layout's wait). */
  laidOut: () => boolean;
  /** Show a tab, or the Overview when this page has no such tab. */
  show: (tab: DomainId | "overview") => void;
  openItem: (area: DomainId, item: AttentionItem) => void;
  /** The link shows the Social tab itself: a Shorts review open on it must not stay over it. */
  bare: () => void;
}

/** The Social tab has read what it draws *item*'s own button from (openOnSocial presses that button). */
function socialRead(root: ParentNode, item: AttentionItem): boolean {
  const { social, streams, shorts } = getSummary();
  if (item.source === "streams") return !!(streams.answer || streams.error);
  if (item.source === "studio") return !!(shorts.answer || shorts.error);
  if (item.source === "social") return !!(social.mountStage || social.error);
  if (item.source === "videos") return !!root.querySelector('button[data-open="place:videos"]');
  return true;
}

export function createOpenTarget(root: HTMLElement, hooks: OpenTargetHooks): { open: (id: string) => void; stop: () => void } {
  let timer: ReturnType<typeof setInterval> | null = null;
  const stop = (): void => {
    if (timer) clearInterval(timer);
    timer = null;
    root.removeEventListener("pointerdown", stop, true);
    root.removeEventListener("keydown", stop, true);
  };

  const open = (raw: string): void => {
    stop();
    const id = raw.replace(/^(?:guest|task):([^:]+).*$/, "streams:$1");
    const source = id.split(":")[0] as AttentionSource;
    const word = id === "social" || id === "needs";
    // A row id is "<source>:<rest>": a bare source name ("videos") is not one, and changes no remembered tab.
    if (!word && !id.includes(":")) return;
    /** When the data wait ends; set by the first look that has the Needs you list. */
    let until = 0;
    /** True once there is nothing more to do. */
    const look = (): boolean => {
      if (!hooks.laidOut()) return false;
      if (word) {
        hooks.show(id === "social" ? "social" : "overview");
        if (id === "social") hooks.bare();
        return true;
      }
      const { data, error } = getAttention();
      if (!data && !error) return false;
      const item = data ? attentionView(data).items.find((row) => row.id === id) : undefined;
      const from = item?.source ?? source;
      if (!Object.hasOwn(AREA_OF, from)) return true;
      const area = AREA_OF[from]!;
      if (!until) {
        until = Date.now() + WAIT_DATA_MS;
        hooks.show(area);
      }
      if (!item) {
        if (area === "social") hooks.bare();
        return true;
      }
      // The activity log's first answer draws the tabs again, which would close what was just opened.
      const activity = getActivity();
      const read = (activity.loaded || !!activity.error) && (area !== "social" || socialRead(root, item));
      if (!read && Date.now() < until) return false;
      hooks.openItem(area, item);
      return true;
    };
    if (look()) return;
    root.addEventListener("pointerdown", stop, true);
    root.addEventListener("keydown", stop, true);
    timer = setInterval(() => {
      if (look()) stop();
    }, WAIT_STEP_MS);
  };

  return { open, stop };
}
