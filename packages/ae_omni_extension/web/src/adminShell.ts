// The Admin Center's page shell (2026-11-14, concept D2; replaces the tile strip and the packed board).
//
// Why: the page was one board of every card with Needs you as its first tile. Reid picked D2: a
// header (title, verdict, refresh), tabs, and on the Overview one grouped Needs you table with a
// health rail beside it. Each area (Ship, Box, Cloud, Accounts) that has a connected card gets a tab
// with that area's Needs you rows on top and its cards in a grid below; Services lists
// every card with its switch and Setup (cardsPanel.ts). A server with four or fewer connected cards gets no area tabs, and its cards sit on
// the Overview under the table.
//
// 2026-12-11: on a server with area tabs the Overview is a summary board (overviewBoard.ts) that says which tab
// to open; the list, the Done list, the quiet tiles, the card wall, the pane and the width bands left it.
//
// The Needs you table is one element (attention.ts keeps loading and acting, needsTable.ts draws).
// It moves into the tab that is showing and limits itself to that tab's area, so there is one
// read, one set of counts and one open row. While the board's Overview shows, it rests in a hidden
// holder on that panel, drawn for the whole list, so the board's Review all is the list's own. The tabs follow the WAI-ARIA Tabs pattern: a tablist,
// tabs with aria-selected and a roving tabindex, arrow keys, Home and End.
//
// The open tab is remembered per viewer in the SDK's `storage.user` (key `admin.tab`), in memory
// when storage is unavailable, the same pattern as sections.ts and cardPrefs.ts.

import type { ExtensionContext } from "@omnigent/extension-sdk";
import { loadActivity, getActivity, onActivity } from "./activityStore";
import { mountActivity } from "./activityPanel";
import { attentionSection } from "./attention";
import { attentionView } from "./attentionView";
import { getAttention, onAttention, setFilter } from "./attentionStore";
import { leaveDeploys } from "./deploys";
import { areaById, type AreaTab, registeredAreas } from "./areas";
import { openPlainLinks } from "./openLink";
import { createOpenTarget } from "./openTarget";
import { CARD_SETTINGS_EVENT, type CardId, type CardSet, doingText, groupOf, mountBoard } from "./board";
import type { AttentionItem, AttentionSource } from "./api";
import { OPEN_SOURCE_EVENT, REVEAL_CARD_EVENT, goToCard } from "./cardNav";
import { CARD_TILES, cardGone, getHidden, onCardState } from "./cardState";
import { openCardsPanel, type OpenCardsPanel } from "./cardsPanel";
import { button, el, replaceChildren } from "./dom";
import { refreshIcon } from "./icons";
import { areaCounts, currentConnected, tabsFor, type TabSpec, unreadSources, sourcesOfArea } from "./needsModel";
import { createNeedsTable, type NeedsTable } from "./needsTable";
import { leaveReview, openOnSocial } from "./overviewBand";
import { mountOverviewBoard } from "./overviewBoard";
import { mountChips, mountRail } from "./rail";
import { mountShortsHost } from "./shortsReview/host";
import { mountShipTab, type ShipTab } from "./ship/tab";
import { mountSocialTab } from "./social/tab";
import { DOMAINS, getTile, mountUpdated, onTiles, refreshAll, type DomainId } from "./tiles";
import { mountVerdict } from "./verdict";
import { cardNotSetUp } from "./board";

export const TAB_KEY = "admin.tab";
export const HIDDEN_NOTE_KEY = "admin.hiddenNote";
export const HIDDEN_NOTE =
  "Hidden cards now hide only the card; their items stay in Needs you.";

export interface Shell {
  main: HTMLElement;
  /** The Needs you panel's root: pass it to activateAttention with `table.hooks`. */
  attention: HTMLElement;
  table: NeedsTable;
  /** Read what this viewer left open last time (the tab, whether the hidden note was seen). */
  loadPrefs: () => Promise<void>;
  /** Draw the tabs and panels once the prefs, the card state and the first tiles are in. */
  layout: () => void;
  /** Show a tab by id (false when this page has no such tab). */
  show: (id: TabSpec["id"]) => boolean;
  /** Open what a link's `?open=` names (openTarget.ts), as soon as the page has read enough. */
  open: (id: string) => void;
  stop: () => void;
}

export interface ShellOptions {
  context: ExtensionContext;
  /** "box": a box admin who is not an OmniGent admin: no tabs, the table and the Box health card. */
  mode: "full" | "box";
  cards: CardSet;
  /**
   * How long the first layout waits for the cards' first tile reads (ms) so a server near the
   * four-card line does not flip its tabs on load. 0 lays out at once (tests).
   */
  settleMs?: number;
}

const PANEL = (id: string): string => `as-panel-${id}`;
const TAB = (id: string): string => `as-tab-${id}`;

export function createShell(options: ShellOptions): Shell {
  const { context, mode, cards } = options;
  const settleMs = options.settleMs ?? 4000;
  const full = mode === "full";
  const attention = attentionSection();
  const verdict = el("p", { class: "admin-verdict", "aria-live": "polite" });
  const updated = el("p", { class: "meta admin-updated" });
  const again = button("", { title: "Read everything again", onClick: () => refreshAll() });
  again.classList.add("btn-icon", "admin-refresh");
  again.setAttribute("aria-label", "Read everything again");
  again.replaceChildren(refreshIcon());
  const note = el("div", { class: "as-note", hidden: true });
  const tabList = el("div", { class: "as-tabs", role: "tablist", "aria-label": "Admin Center sections", hidden: !full });
  const body = el("div", { class: "as-body" });
  const main = el(
    "main",
    { class: "fabric admin as" },
    el("header", { class: "fabric-top" }, el("h1", { class: "fabric-h" }, "Admin Center"), verdict, updated, again),
    note,
    tabList,
    body,
  );
  openPlainLinks(context, main);

  let active: TabSpec["id"] = "overview";
  let tabs: TabSpec[] = [];
  let signature = "";
  let slots = new Map<string, HTMLElement>();
  let stopBoards: Array<() => void> = [];
  let stopRail: Array<() => void> = [];
  let services: OpenCardsPanel | null = null;
  /** The Ship tab's page (ship/tab.ts); null on a server with no such tab. */
  let ship: ShipTab | null = null;
  /** The registered areas' tabs (areas.ts), by id. */
  const areaPages = new Map<string, AreaTab>();
  /** The Activity tab's page (activityPanel.ts); null on a server with no such tab. */
  let activity: { shown: () => void } | null = null;
  // The Services panel does not depend on the tab list: one node for the page's life, so a token being
  // typed, the open row and focus survive a rebuild of the tabs (it is never detached).
  const servicesPanel = el(
    "section",
    { class: "as-panel as-panel-services", role: "tabpanel", id: PANEL("services"), "aria-labelledby": TAB("services"), hidden: true },
    el("div", { class: "as-services" }),
  );
  let pending = false;
  let settleTimer: ReturnType<typeof setTimeout> | null = null;
  let tabMemory: string | null = null;
  let noteSeen = false;
  let stopped = false;
  const stops: Array<() => void> = [];

  // The table goes where it is needed; an area tab limits it to that area.
  const table = createNeedsTable({
    openTab: (area) => show(area),
    hasTab: (area) => tabs.some((tab) => tab.id === area),
    openCard: (card, area, url) => {
      // A phone's opened item would lie over the card. (Social opens its post over the sheet and comes back to it.)
      if (area !== "social") table.closeSheet();
      if (!show(area)) show("overview");
      else if (card === "git" && url && ship?.openRepo(url)) return;
      goToCard(card);
    },
    openSocial: (item) => {
      if (!tabs.some((tab) => tab.id === "social")) return false;
      table.closeSheet();
      show("social");
      openOnSocial(body.querySelector(`#${PANEL("social")}`) ?? body, item.source, item);
      return true;
    },
  });


  // ── prefs ─────────────────────────────────────────────────────────────────

  const loadPrefs = async (): Promise<void> => {
    const views = registeredAreas().map((area) => area.loadPrefs(context));
    try {
      const saved = await context.storage.user.get<unknown>(TAB_KEY);
      if (typeof saved === "string") tabMemory = saved;
      noteSeen = (await context.storage.user.get<unknown>(HIDDEN_NOTE_KEY)) === true;
    } catch {
      // Storage unavailable: the Overview, and the note shows until this visit's dismissal.
    }
    await Promise.all(views);
    // The activity log decides whether the Activity tab exists. It is started here and never waited
    // for: a slow or missing route must not hold the page up, and the tab appears when it answers.
    if (full) void loadActivity(context, true);
  };

  const remember = (key: string, value: unknown): void => {
    try {
      context.storage.user.set(key, value).catch(() => {
        // Refused: remembered in memory until the page closes.
      });
    } catch {
      // The same, refused before a promise was made.
    }
  };

  // ── the one-time note for a viewer who has hidden cards ───────────────────

  const drawNote = (): void => {
    const show = full && getHidden().size > 0 && !noteSeen;
    note.hidden = !show;
    if (!show) {
      replaceChildren(note, []);
      return;
    }
    if (note.childElementCount) return;
    const gotIt = button("Got it", { title: "Do not show this note again", onClick: () => {
      noteSeen = true;
      remember(HIDDEN_NOTE_KEY, true);
      drawNote();
    } });
    note.append(el("span", {}, HIDDEN_NOTE), " ", gotIt);
  };

  // ── tabs ──────────────────────────────────────────────────────────────────

  const badgeOf = (id: TabSpec["id"]): { text: string; tone: "urgent" | "review" | "ok" } | null => {
    const { data } = getAttention();
    if (!data || id === "services" || id === "activity") return null;
    const unread = unreadSources(data);
    let urgent: number;
    let review: number;
    let questioned: boolean;
    if (id === "overview") {
      const view = attentionView(data);
      urgent = view.urgent;
      review = view.review;
      questioned = unread.size > 0;
    } else {
      const counts = areaCounts(id);
      if (!counts) return null;
      urgent = counts.urgent;
      review = counts.review;
      questioned = sourcesOfArea(id).some((source) => unread.has(source));
    }
    const total = urgent + review;
    if (!total && !questioned) return null;
    return { text: `${total || ""}${questioned ? "?" : ""}`, tone: urgent ? "urgent" : "review" };
  };

  const drawQuiet = (): void => {
    const { data } = getAttention();
    const quiet = !!data && attentionView(data).empty && unreadSources(data).size === 0;
    for (const node of body.querySelectorAll<HTMLElement>(".as-ov:not(.as-ov-box)")) node.classList.toggle("is-quiet", quiet);
  };

  const drawBadges = (): void => {
    drawQuiet();
    for (const tab of tabs) {
      const node = tabList.querySelector<HTMLElement>(`#${TAB(tab.id)} .as-badge`);
      if (!node) continue;
      const badge = badgeOf(tab.id);
      node.hidden = !badge;
      node.textContent = badge?.text ?? "";
      node.className = `as-badge as-badge-${badge?.tone ?? "ok"}`;
      node.setAttribute("aria-label", badge ? `${badge.text.replace("?", " (some could not be read)")} in Needs you` : "");
    }
  };

  const select = (id: TabSpec["id"], focus = false, save = true): void => {
    // A source filter belongs to the tab it was set on; another tab starts from the whole list. So does a phone's sheet.
    if (id !== active) {
      table.closeSheet();
      setFilter(null);
      // The Deploys card is on Ship, or on the Overview of a small server.
      if (body.querySelector(`#${PANEL(active)} .admin-card-deploys`)) leaveDeploys();
      if (active === "services") services?.leave();
    }
    const back = id === "services" && active !== "services";
    active = id;
    for (const tab of tabs) {
      const node = tabList.querySelector<HTMLElement>(`#${TAB(tab.id)}`);
      const on = tab.id === id;
      node?.setAttribute("aria-selected", String(on));
      if (node) node.tabIndex = on ? 0 : -1;
      const panel = body.querySelector<HTMLElement>(`#${PANEL(tab.id)}`);
      if (panel) panel.hidden = !on;
    }
    if (focus) tabList.querySelector<HTMLElement>(`#${TAB(id)}`)?.focus();
    // The table sits in the showing tab and is limited to that tab's area.
    const slot = slots.get(id);
    if (slot) {
      if (attention.parentElement !== slot) slot.prepend(attention);
      table.setArea(id === "overview" || id === "services" || id === "activity" ? null : id);
    }
    if (id === "services" && services) {
      if (back) services.enter();
    } else if (id === "services") {
      const host = servicesPanel.querySelector<HTMLElement>(".as-services");
      if (host) services = openCardsPanel(context, {
          into: host,
          notSetUp: (card) => cardNotSetUp(card as CardId),
          // A registered area has no tile to speak for it: its rows are its own tab.
          doing: (card) => areaById(card)?.servicesLine ?? doingText(card as CardId),
        });
    }
    if (id === "activity") activity?.shown();
    if (save) {
      tabMemory = null;
      remember(TAB_KEY, id);
    }
  };

  const show = (id: TabSpec["id"]): boolean => {
    if (!tabs.some((tab) => tab.id === id)) return false;
    select(id);
    return true;
  };

  const onTabKey = (event: KeyboardEvent): void => {
    const at = tabs.findIndex((tab) => tab.id === active);
    const move = (to: number): void => {
      event.preventDefault();
      const next = tabs[(to + tabs.length) % tabs.length];
      if (next) select(next.id, true);
    };
    if (event.key === "ArrowRight") move(at + 1);
    else if (event.key === "ArrowLeft") move(at - 1);
    else if (event.key === "Home") move(0);
    else if (event.key === "End") move(tabs.length - 1);
  };

  const openSource = (area: DomainId, source: AttentionSource, item?: AttentionItem): void => {
    if (!show(area)) return;
    if (area === "social") openOnSocial(body.querySelector(`#${PANEL(area)}`) ?? body, source, item);
    else if (areaById(area)) areaPages.get(area)?.open(item);
    else if (area === "ship" && ship) ship.openSource(source, item?.id);
    else table.openSource(source, item?.id);
  };

  const target = createOpenTarget(main, {
    laidOut: () => ready && !pending,
    show: (tab) => {
      table.closeSheet();
      if (!show(tab)) show("overview");
    },
    // Without that tab (few cards, all on the Overview) the link is ignored: the one list cannot target a row.
    openItem: (area, item) => openSource(area, item.source, item),
    bare: () => {
      const panel = body.querySelector<HTMLElement>(`#${PANEL("social")}`);
      if (panel) leaveReview(panel);
    },
  });

  // ── the panels ────────────────────────────────────────────────────────────

  // *area* is the area tab the board is on: its lane width (board.ts lanePlan).
  const board = (ids: CardId[], single = false, area?: DomainId): { node: HTMLElement; stop: () => void } => {
    const subset: CardSet = {};
    for (const id of ids) if (cards[id]) subset[id] = cards[id];
    const node = el("div", { class: "admin-board as-board" });
    // One card and no panel to open: the gear stays out (style.css).
    if (single) node.dataset.single = "";
    // The Social tab shows its cards one at a time in the stage, never folded (board.ts folds).
    if (area === "social") node.dataset.unfolded = "";
    const mounted = mountBoard(main, node, subset, undefined, area);
    mounted.refold();
    return { node, stop: mounted.stop };
  };

  const rebuild = (): void => {
    for (const stop of stopBoards) stop();
    for (const stop of stopRail) stop();
    stopBoards = [];
    stopRail = [];
    ship = null;
    areaPages.clear();
    activity = null;
    slots = new Map();
    const panels: HTMLElement[] = [];
    const tabNodes: HTMLElement[] = [];
    let mountLater: (() => () => void) | null = null;
    const cardIds = (area: DomainId): CardId[] =>
      (Object.keys(cards) as CardId[]).filter((id) => groupOf(id) === area);
    // Area tabs are the four area tabs only: the Activity tab does not make a four-card server an area server.
    const areaTabs = tabs.some((tab) => DOMAINS.some((domain) => domain.id === tab.id));
    const tabsHooks = {
      openTab: (area: DomainId) => void show(area),
      tabs: (area: DomainId) => tabs.some((tab) => tab.id === area),
      activity: tabs.some((tab) => tab.id === "activity") ? () => void show("activity") : null,
    };

    for (const tab of tabs) {
      tabNodes.push(
        el(
          "button",
          {
            type: "button",
            class: "as-tab",
            role: "tab",
            id: TAB(tab.id),
            "aria-controls": PANEL(tab.id),
            "aria-selected": "false",
            tabindex: "-1",
          },
          el("span", { class: "as-tab-name" }, tab.label),
          el("span", { class: "as-badge", hidden: true }),
        ),
      );
      if (tab.id === "services") continue;
      if (tab.id === "activity") {
        const host = el("div", {});
        panels.push(
          el(
            "section",
            { class: "as-panel as-panel-activity", role: "tabpanel", id: PANEL("activity"), "aria-labelledby": TAB("activity"), hidden: true },
            host,
          ),
        );
        const mounted = mountActivity(host, { context, openTab: tabsHooks.openTab, hasTab: tabsHooks.tabs });
        activity = mounted;
        stopRail.push(mounted.stop);
        continue;
      }
      const panel = el("section", { class: `as-panel as-panel-${tab.id}`, role: "tabpanel", id: PANEL(tab.id), "aria-labelledby": TAB(tab.id), hidden: true });
      if (tab.id === "overview" && areaTabs) {
        // The summary board (2026-12-11). The list rests in a hidden holder here while the Overview shows, so it keeps
        // drawing the whole list and its Review all, and moves into an area tab's slot when one opens.
        const holder = el("div", { class: "as-slot as-holder", hidden: true });
        slots.set("overview", holder);
        const host = el("div", { class: "as-ob" });
        panel.append(host, holder);
        // Mounted once every tab node exists: its first draw marks their tabs.
        mountLater = () => mountOverviewBoard(host, {
            openTab: (area) => {
              // The board counts what needs the owner, so its Ship band opens that place.
              if (show(area) && area === "ship") ship?.openNeeds();
            },
            hasTab: tabsHooks.tabs,
            openSource,
            review: () => table.reviewAll(),
            onReview: (listener) => table.onDraw(listener),
          });
      } else if (tab.id === "overview") {
        // Four or fewer connected cards: no area tabs, and the cards sit under the table beside the health rail.
        const slot = el("div", { class: "as-slot" });
        slots.set("overview", slot);
        const chips = el("div", { class: "as-chips" });
        const main_ = el("div", { class: "as-ov-main" }, chips, slot);
        const all = board((Object.keys(cards) as CardId[]));
        stopBoards.push(all.stop);
        main_.append(all.node);
        const rail = el("aside", { class: "as-rail", "aria-label": "Health by area" });
        // A quiet day (nothing needs you, every source read): the same blocks as large tiles under the line.
        const tiles = el("div", { class: "as-tiles", "aria-label": "Health by area", role: "group" });
        main_.append(tiles);
        panel.append(el("div", { class: "as-ov" }, main_, rail));
        stopRail.push(mountRail(rail, tabsHooks), mountRail(tiles, tabsHooks), mountChips(chips, tabsHooks));
      } else {
        const slot = el("div", { class: "as-slot" });
        slots.set(tab.id, slot);
        const area = board(cardIds(tab.id), false, tab.id);
        stopBoards.push(area.stop);
        // The Social tab's top level (social/tab.ts, 2026-12-21): a left list of places beside one
        // stage. The Needs you table and the cards stay mounted inside it, so they keep reading while hidden.
        if (tab.id === "social") {
          const host = el("div", { class: "st-host" });
          panel.append(host);
          stopRail.push(mountSocialTab(host, { context, needs: slot, board: area.node }));
          // The Shorts review opens in place of this panel's body (shortsReview/host.ts, 2026-12-19); the rail's
          // Review Shorts and the Needs you row both reach it through shortsReview/nav.ts.
          stopRail.push(mountShortsHost({ context, panel, showTab: () => show("social") }));
        } else if (tab.id === "ship") {
          // The Ship tab (ship/tab.ts, 2026-12-22): the deploy line over a side list beside one stage.
          const host = el("div", {});
          panel.append(host);
          ship = mountShipTab(host, { needs: slot, board: area.node, cards, table });
          stopRail.push(ship.stop);
        } else if (areaById(tab.id)) {
          // A registered area draws its own page; the Needs you list rests here, out of sight.
          const host = el("div", {});
          slot.hidden = true;
          panel.append(host, slot);
          const page = areaById(tab.id)!.mountTab(host, { context });
          areaPages.set(tab.id, page);
          stopRail.push(page.stop);
        } else panel.append(slot, area.node);
      }
      panels.push(panel);
    }
    if (mountLater) stopRail.push(mountLater());
    replaceChildren(tabList, tabNodes);
    // How style.css lays them out on a narrow page ("Every tab in sight").
    const count = tabNodes.length;
    tabList.dataset.grid = count >= 6 ? "many" : count >= 4 ? "few" : "";
    if (!tabList.dataset.grid) delete tabList.dataset.grid;
    tabList.style.setProperty("--as-cols", count === 5 || count === 6 ? "3" : "4");
    // Every panel but Services is replaced; Services stays where it is, last.
    if (servicesPanel.parentElement !== body) body.append(servicesPanel);
    for (const child of [...body.children]) if (child !== servicesPanel) child.remove();
    for (const panel of panels) body.insertBefore(panel, servicesPanel);
    for (const node of tabNodes) {
      node.addEventListener("click", () => select(node.id.replace("as-tab-", "") as TabSpec["id"]));
      node.addEventListener("keydown", onTabKey);
    }
  };

  let ready = false;
  const relayout = (): void => {
    if (stopped) return;
    tabList.hidden = !full || pending;
    if (!full) {
      // A box admin: no tabs; the table, and the Box health card beside it.
      tabs = [{ id: "overview", label: "Overview" }];
      const slot = el("div", { class: "as-slot" });
      const here = board(Object.keys(cards) as CardId[], true);
      stopBoards.push(here.stop);
      body.replaceChildren(el("div", { class: "as-ov as-ov-box" }, el("div", { class: "as-ov-main" }, slot), here.node));
      slots.set("overview", slot);
      slot.prepend(attention);
      table.setArea(null);
      return;
    }
    const next = tabsFor(currentConnected(new Set(Object.keys(cards))), getActivity().loaded);
    const nextSignature = next.map((tab) => tab.id).join(",");
    if (nextSignature !== signature) {
      const previous = active;
      // The tabs and boards are drawn again; a control that had the focus keeps it (the cards move,
      // they are not rebuilt), and a note or board that goes away hands it to the showing board.
      const focused = document.activeElement as HTMLElement | null;
      const hadFocus = !!focused && body.contains(focused);
      tabs = next;
      signature = nextSignature;
      rebuild();
      const wanted = tabs.some((tab) => tab.id === previous && previous !== "overview")
        ? previous
        : tabs.some((tab) => tab.id === tabMemory)
          ? (tabMemory as TabSpec["id"])
          : "overview";
      // The first list decides whether a registered area has a tab: a saved choice of it waits for that answer.
      if (!areaById(tabMemory ?? "") || getAttention().data) tabMemory = null;
      select(wanted, false, false);
      table.redraw();
      if (hadFocus && focused) {
        if (focused.isConnected) focused.focus({ preventScroll: true });
        else {
          const target = body.querySelector<HTMLElement>(`#${PANEL(active)} .admin-board`) ?? tabList.querySelector<HTMLElement>(`#${TAB(active)}`);
          if (target) {
            if (!target.matches("button")) target.tabIndex = -1;
            target.focus({ preventScroll: true });
          }
        }
      }
    }
    drawBadges();
    drawNote();
  };

  /** True once every card on the page has had a tile read (or has none to give). */
  const settled = (): boolean =>
    (Object.keys(cards) as CardId[]).every(
      (id) => cardGone(id) || CARD_TILES[id].length === 0 || CARD_TILES[id].some((tile) => getTile(tile) !== undefined),
    );
  const finishSettle = (): void => {
    if (!pending) return;
    pending = false;
    if (settleTimer) clearTimeout(settleTimer);
    settleTimer = null;
    relayout();
  };

  /**
   * The first call (after the prefs and the card state are in) starts the tabs. A full page waits for
   * the cards' first tile reads before it decides which tabs to draw, so a server near the four-card
   * line does not flip them on load; until then only the table shows. A timer caps the wait.
   */
  const layout = (): void => {
    ready = true;
    if (!full || settleMs <= 0 || settled()) {
      relayout();
      return;
    }
    pending = true;
    tabList.hidden = true;
    const slot = el("div", { class: "as-slot" });
    slots = new Map([["overview", slot]]);
    body.replaceChildren(el("div", { class: "as-ov" }, el("div", { class: "as-ov-main" }, slot)), servicesPanel);
    slot.prepend(attention);
    table.setArea(null);
    settleTimer = setTimeout(finishSettle, settleMs);
  };
  const follow = (): void => {
    if (!ready) return;
    if (pending) {
      if (settled()) finishSettle();
      return;
    }
    relayout();
  };

  // ── wiring ────────────────────────────────────────────────────────────────

  mountUpdated(updated);
  mountVerdict(verdict, { fine: full });
  main.addEventListener(CARD_SETTINGS_EVENT, (event) => {
    if (!full) return;
    const detail = (event as CustomEvent<CardId | null>).detail;
    if (!show("services")) return;
    if (detail) services?.show(detail);
  });
  main.addEventListener(OPEN_SOURCE_EVENT, (event) => {
    const { source, id } = (event as CustomEvent<{ source: AttentionSource; id: string }>).detail;
    // Without a Box tab (few cards, all on the Overview) the card filters the list itself.
    if (!show("box")) return;
    table.openSource(source, id);
    event.preventDefault();
  });
  main.addEventListener(REVEAL_CARD_EVENT, (event) => {
    const id = (event as CustomEvent<CardId>).detail;
    const area = groupOf(id);
    // A phone's opened item would lie over the band a Clean up or a Renew leads to.
    if (area === "box") table.closeSheet();
    if (!show(area)) show("overview");
    // The Ship tab shows one place at a time: the card's comes first, now that its width can be read.
    else if (area === "ship") ship?.reveal(id);
  });
  if (full) {
    stops.push(onTiles(follow), onCardState(follow));
  }
  stops.push(onAttention(drawBadges));
  // A registered area's tab comes and goes with its source in the list (needsModel.ts connectedCards).
  if (full) stops.push(onAttention(follow));
  // The log is read again (at most every 30 s) whenever Needs you is, and the tabs follow when the
  // route first answers or stops answering.
  stops.push(
    onAttention(() => {
      if (full) void loadActivity(context);
    }),
    onActivity(() => {
      if (full) follow();
    }),
  );

  return {
    main,
    attention,
    table,
    loadPrefs,
    layout,
    show,
    open: target.open,
    stop: () => {
      stopped = true;
      target.stop();
      if (settleTimer) clearTimeout(settleTimer);
      table.dispose();
      for (const stop of stops) stop();
      for (const stop of stopBoards) stop();
      for (const stop of stopRail) stop();
      services?.close();
      services = null;
    },
  };
}
