// The Admin Center's Home security card (2026-11-08): one line on the home network's health,
// the open alert count, the last scan, the firewall's state, and two links out.
//
// Why: the owner's home app shows his network's health and will soon show a firewall's status.
// He wanted that status beside the other cards, with a link to the home app's Security tab when
// something needs a person. The card reads `GET /v1/ae/home-security`
// (ae_omni_policies/home_security.py), which carries a few labels and one count: never an
// alert's text, a device name or an address. The server reads the home app; it never talks to
// the firewall.
//
// States, worst first: unreachable (the home app did not answer), Firewalla down, alerts, scan
// stale, OK. A stale summary says nothing current about the firewall, so a stale answer never
// reads "Firewalla down" (the row says "old"), and alerts on a stale scan read "(old scan)". A server with no home app address answers off, which api.ts turns into an
// admin_only error; that is the "Not set up" tile, and the card leaves the board.
//
// Polling: every 60 s and on focus; a scheduled read is skipped while the tab is hidden, and
// deactivate stops it. After an admin_only answer it looks again every ADMIN_RECHECK_MS only.
//
// 2026-12-10 (PR 1 of the Social tab plan, the owner's pick from the r2 mockup): on the Overview the card
// is one button beside the BOX heading (wall.ts draws it from homeButtonView), and Box health takes the
// whole Box row. Why: the card's three rows said one thing, and the next step (look into the alerts) was
// a scroll away in Needs you. The button's first line is the folded line above, its second the firewall
// and the scan's age; with open alerts it reads Investigate and starts one chat on every open home alert
// (the panel's source batch, attention.ts). Otherwise it opens the Box tab at this card, which keeps
// every row and both links out.
//
// 2026-12-23 (the owner's vote): the card is a band (board.ts bandCard) and its rows are a picture of the
// path: Internet, Firewalla, Home, joined by a line that is dashed and red when the firewall is down. Why:
// "is the way into the house guarded, and is anything wrong inside?" is one look. The house says the count
// and the title of the first home item in Needs you (attentionStore.ts, so an admin's own list), and "Look
// into it" jumps there. Every colour comes with words.

import type { ExtensionContext } from "@omnigent/extension-sdk";
import {
  ADMIN_RECHECK_MS,
  describeError,
  fetchHomeSecurity,
  type HomeSecurityStatus,
  isAdminOnly,
} from "./api";
import { onAttention, showInNeedsYou, sourceItems } from "./attentionStore";
import { type BandTone, type BandWords, notRefreshed, setBandState } from "./board";
import { openSourceItem } from "./cardNav";
import { el, focusedControl, replaceChildren, restoreFocus } from "./dom";
import { closeOpenHint, hint } from "./hint";
import { chevronRightIcon, globeIcon, guardIcon, houseIcon, shieldCheckIcon } from "./icons";
import { type Health, registerRefresh, setTile, staleTile, type Tile } from "./tiles";

export const POLL_MS = 60_000;
export const SETTINGS_HINT =
  "AE_HOME_SECURITY_URL is where the home app answers. AE_HOME_SECURITY_LINK is the page people open for its Security tab.";

export type StateKind = "unreachable" | "firewall" | "stale" | "alerts" | "ok";

/** A link only when a browser and the server read it the same way (2026-11-08, review). */
function parsed(raw: unknown): URL | null {
  if (typeof raw !== "string" || !raw || raw.length > 500 || raw.includes("\\")) return null;
  for (const ch of raw) {
    const code = ch.charCodeAt(0);
    if (code <= 0x20 || code === 0x7f) return null;
  }
  try {
    const url = new URL(raw);
    return url.username || url.password || !url.hostname ? null : url;
  } catch {
    return null;
  }
}

/** An http or https link with no userinfo, as the browser reads it, else null. */
export function safeLink(raw: unknown): string | null {
  const url = parsed(raw);
  return url && (url.protocol === "https:" || url.protocol === "http:") ? url.href : null;
}

/** An https link to firewalla.net or a subdomain, as the browser reads it, else null. */
export function safePortal(raw: unknown): string | null {
  const url = parsed(raw);
  if (!url || url.protocol !== "https:") return null;
  const host = url.hostname.toLowerCase();
  return host === "firewalla.net" || host.endsWith(".firewalla.net") ? url.href : null;
}

/** The card's state from the server's answer; the worst thing wins. */
export function stateOf(data: HomeSecurityStatus): StateKind {
  if (!data.reachable) return "unreachable";
  const fw = data.firewalla;
  // A stale summary is not news about the firewall.
  if (fw && !data.stale && (fw.api === "down" || fw.boxOnline === false)) return "firewall";
  if (data.alerts > 0) return "alerts";
  return data.stale ? "stale" : "ok";
}

/**
 * Whether the firewall lets the words and the tone say all is well: seen online, or none is set up. One the
 * home app reports on without knowing whether it is online does not.
 */
const firewallSeen = (data: HomeSecurityStatus): boolean => !data.firewalla || data.firewalla.boxOnline === true;

/** The folded line: "Home OK", "Home: 2 alerts", "Firewalla down", "Home unreachable". */
export function tileText(data: HomeSecurityStatus): string {
  switch (stateOf(data)) {
    case "unreachable":
      return "Home unreachable";
    case "firewall":
      return "Firewalla down";
    case "stale":
      return "Home: scan stale";
    case "alerts":
      return `Home: ${data.alerts} ${data.alerts === 1 ? "alert" : "alerts"}${data.stale ? " (old scan)" : ""}`;
    default:
      return firewallSeen(data) ? "Home OK" : "Home: no alerts";
  }
}

/** "5 min ago", "3 h ago", "2 d ago"; an empty string for a missing or unreadable time. */
export function agoText(iso: string | null | undefined, now = Date.now()): string {
  const at = iso ? Date.parse(iso) : Number.NaN;
  if (Number.isNaN(at)) return "";
  const minutes = Math.floor(Math.max(0, now - at) / 60_000);
  if (minutes < 1) return "just now";
  if (minutes < 60) return `${minutes} min ago`;
  const hours = Math.floor(minutes / 60);
  return hours < 48 ? `${hours} h ago` : `${Math.floor(hours / 24)} d ago`;
}

/** The firewall row's words. */
export function firewallText(data: HomeSecurityStatus): string {
  const fw = data.firewalla;
  if (!fw) return "Not reported";
  let text = "Unknown";
  if (fw.api === "down") text = "Cannot be reached";
  else if (fw.boxOnline === false) text = "Box offline";
  else if (fw.api === "up") text = fw.boxOnline === true ? "Up, box online" : "Up";
  // From a stale summary: say it is old rather than current.
  return data.stale && text !== "Unknown" ? `${text} (old)` : text;
}

export function homeSecurityTile(data: HomeSecurityStatus | null, error: unknown): Tile {
  if (!data) {
    // An off card or a non-admin answers admin_only: nothing to show, so the card leaves the board.
    if (error && isAdminOnly(error)) {
      return { id: "homesecurity", value: "Not set up", note: "", health: "idle", notSetUp: true };
    }
    return {
      id: "homesecurity",
      value: error ? "Unknown" : "Reading...",
      note: error ? "could not be read" : "",
      health: error ? "attention" : "idle",
    };
  }
  const kind = stateOf(data);
  const health: Health = kind === "ok" ? (firewallSeen(data) ? "ok" : "idle") : kind === "unreachable" || kind === "firewall" ? "problem" : "attention";
  const text = tileText(data);
  const scan = agoText(data.lastScan);
  return {
    id: "homesecurity",
    value: text,
    summary: text,
    brief: text,
    note: scan ? `scan ${scan}` : "",
    health,
    // The words name an old scan themselves (tileText).
    dot: true,
  };
}

// ── the card ────────────────────────────────────────────────────────────────

/** The card's body; activateHomeSecurity fills it. */
export function homeSecuritySection(): HTMLElement {
  return el("div", { class: "admin-hs" }, el("div", { class: "hs-body" }));
}

const outLink = (text: string, href: string, short?: string): HTMLElement =>
  el(
    "a",
    { class: "btn btn-quiet band-btn hs-link", href, target: "_blank", rel: "noopener noreferrer", "data-place": text === "Firewalla" ? text : `the ${text}` },
    el("span", {}, short ?? text, short ? el("span", { class: "band-long" }, text.slice(short.length)) : null),
    chevronRightIcon(),
  );

const alertCount = (n: number): string => `${n} ${n === 1 ? "alert" : "alerts"}`;

/** The band's state in words. */
export function stateWords(data: HomeSecurityStatus | null, error: unknown): BandWords {
  if (!data) {
    if (!error) return { text: "Reading...", tone: "idle" };
    return isAdminOnly(error) ? { text: "Not set up", tone: "idle" } : { text: "Could not be read", short: "Not read", tone: "warn" };
  }
  const title = error ? "The last read failed; this is the answer before it." : undefined;
  switch (stateOf(data)) {
    case "unreachable":
      return { text: "No answer", tone: "err", title: "The home app did not answer." };
    case "firewall":
      return { text: "Firewall is offline", short: "Firewall offline", tone: "err", title };
    case "alerts":
      return { text: alertCount(data.alerts), tone: "warn", title };
    case "stale":
      return { text: "Scan is late", tone: "warn", title };
    default:
      return firewallSeen(data)
        ? { text: "All quiet", tone: "ok", title }
        : { text: "No alerts, firewall not known", short: "No alerts", tone: "idle", title };
  }
}

/** "Last scan 3:33 AM, on time."; a scan of another day by its date. */
export function scanText(data: HomeSecurityStatus, now = Date.now()): string {
  const at = data.lastScan ? new Date(data.lastScan) : null;
  if (!at || Number.isNaN(at.getTime())) return "No scan yet.";
  const when =
    at.toDateString() === new Date(now).toDateString()
      ? at.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" })
      : at.toLocaleDateString([], { month: "short", day: "numeric" });
  // With no answer nobody knows whether a newer scan ran.
  return `Last scan ${when}${!data.reachable ? "" : data.stale ? ", late" : ", on time"}.`;
}

interface PathNode {
  name: string;
  words: string;
  tone: BandTone | "plain";
  title?: string;
}

/** The three ends of the path, as drawn. */
export function pathOf(data: HomeSecurityStatus, alertTitle: string | null): [PathNode, PathNode, PathNode] {
  const outside: PathNode = { name: "Internet", words: "outside", tone: "plain" };
  if (!data.reachable) {
    return [{ ...outside, words: "No answer", tone: "idle" }, { name: "Firewalla", words: "No answer", tone: "idle" }, { name: "Home", words: "No answer", tone: "idle" }];
  }
  const fw = data.firewalla;
  const down = stateOf(data) === "firewall";
  // Online only when the box itself says so: null is "not known", never a green line.
  const now = !fw ? "Not reported" : fw.api === "down" || fw.boxOnline === false ? "Offline" : fw.boxOnline === true ? "Online" : "Not known";
  const wall: PathNode = {
    name: "Firewalla",
    // From a late scan: old news, so no colour claims it is up or down.
    words: data.stale && now.endsWith("line") ? `${now} (old)` : now,
    tone: down ? "err" : now === "Online" && !data.stale ? "ok" : "idle",
    title: `Firewalla: ${firewallText(data)}`,
  };
  const house: PathNode = data.alerts
    ? { name: alertCount(data.alerts), words: alertTitle ?? "", tone: "warn", title: alertTitle ?? undefined }
    : { name: "Home", words: data.stale ? "Scan is late" : "No alerts", tone: data.stale ? "warn" : "ok" };
  return [outside, wall, house];
}

function pathNode(node: PathNode, icon: SVGElement): HTMLElement {
  return el(
    "li",
    { class: "hs-node", "data-tone": node.tone, title: node.title },
    icon,
    el("b", {}, node.name),
    node.words ? el("span", { class: "hs-words" }, node.words) : null,
  );
}

/** Draw the band from a good answer, or from a failed read. */
export function renderHomeSecurity(
  body: HTMLElement,
  words: HTMLElement | null,
  data: HomeSecurityStatus | null,
  error: unknown,
  now = Date.now(),
  /** When *data* was read, for saying how old it is once reads fail. */
  at = 0,
): void {
  const old = data && !isAdminOnly(error) ? notRefreshed(at, error, POLL_MS, now) : null;
  setBandState(words, old ?? stateWords(data, error));
  const item = sourceItems("home")?.[0] ?? null;
  const alertTitle = item?.title ?? null;
  const page = safeLink(data?.link);
  const portal = safePortal(data?.portalUrl);
  // The poll mostly brings the same answer with a new read time: compare what is shown, and leave the
  // page (its focus, an open hint) alone when that is the same.
  const sig = JSON.stringify([
    data && [data.reachable, pathOf(data, alertTitle), scanText(data, now), !!data.alerts, page, portal, item?.id],
    error ? describeError(error) : null,
  ]);
  if (body.dataset.sig === sig) return;
  body.dataset.sig = sig;
  // An open hint listens on the document; close it before its button goes.
  if (body.querySelector('.ae-hint-btn[aria-expanded="true"]')) closeOpenHint();
  if (!data) {
    replaceChildren(body, [
      el(
        "p",
        { class: error ? "hs-note" : "meta" },
        error ? `Could not read home security: ${describeError(error)}` : "Reading...",
      ),
    ]);
    return;
  }
  const [outside, wall, house] = pathOf(data, alertTitle);
  // The way through is only drawn whole and green while the firewall is known to be up.
  const line = () => el("li", { class: "hs-line", "data-tone": wall.tone, "aria-hidden": "true" });
  // Only with an item to open: the server's count can run ahead of the list.
  const look = data.alerts && item
    ? el("button", { type: "button", class: "btn btn-quiet band-btn hs-look", title: "Show the home alerts in Needs you" }, "Look into it", chevronRightIcon())
    : null;
  look?.addEventListener("click", () => {
    // The tabs' page opens the item itself; without one, the panel is filtered to the home app.
    if (!openSourceItem(body, "home", item!.id)) showInNeedsYou("home");
  });
  const about = hint(SETTINGS_HINT, "Home security");
  about.querySelector("button")!.dataset.focusKey = "home:about";
  const focused = focusedControl(body);
  replaceChildren(body, [
    data.reachable
      ? null
      : el("p", { class: "hs-note" }, "The home app did not answer."),
    error ? el("p", { class: "hs-note" }, `Showing the last answer: ${describeError(error)}`) : null,
    el(
      "ul",
      { class: "hs-path", "aria-label": "The way into the house" },
      pathNode(outside, globeIcon()),
      line(),
      pathNode(wall, guardIcon(32)),
      line(),
      pathNode(house, houseIcon()),
    ),
    el(
      "div",
      { class: "band-foot hs-foot" },
      el("span", { class: "hs-scan" }, scanText(data, now)),
      el("div", { class: "band-acts" }, look, page ? outLink("Security page", page, "Security") : null, portal ? outLink("Firewalla", portal) : null, about),
    ),
  ]);
  restoreFocus(body, focused);
}

// ── the Overview's button (2026-12-10) ──────────────────────────────────────

/** The button's colour: amber for alerts or a stale scan, red for a firewall down or no answer, else neutral. */
export type ButtonTone = "ok" | "warn" | "err";

/** What the button's action does now (attentionStore.ts HomeAction, as the panel answers it). */
export type ButtonAct = "investigate" | "chat" | "open";

export interface HomeButtonView {
  line: string;
  sub: string;
  tone: ButtonTone;
  act: ButtonAct;
  /** The button's whole name for a screen reader and its tooltip. */
  label: string;
}

/** The firewall's state in two or three words for the button's second line; empty when not reported. */
export function firewallShort(data: HomeSecurityStatus): string {
  if (!data.reachable) return "Home app not answering";
  const fw = data.firewalla;
  if (!fw) return "";
  let text = "Firewalla state unknown";
  if (fw.api === "down") text = "Firewalla down";
  else if (fw.boxOnline === false) text = "Firewalla box offline";
  else if (fw.api === "up") text = "Firewalla up";
  return data.stale && text !== "Firewalla state unknown" ? `${text} (old)` : text;
}

/** The tone of a state: the same worst-first order as the band's. */
export function toneOf(kind: StateKind): ButtonTone {
  if (kind === "ok") return "ok";
  return kind === "firewall" || kind === "unreachable" ? "err" : "warn";
}

/**
 * The button for the card's last answer, or null when there is none to show yet (the first read is out).
 * *action* is what the Needs you panel can do with the home alerts: start one Investigate chat
 * ("investigate"), open the chat that already holds them ("chat"), or nothing ("open": the click opens the
 * Box tab at the card). Investigate shows only while the answer counts open alerts.
 */
export function homeButtonView(
  data: HomeSecurityStatus | null,
  error: unknown,
  action: ButtonAct,
  now = Date.now(),
): HomeButtonView | null {
  // An admin only answer hides the button even over an older good read (review round 1, 2026-12-10).
  if (error && isAdminOnly(error)) return null;
  if (!data) {
    if (!error) return null;
    return {
      line: "Home security unknown",
      sub: "could not be read",
      tone: "warn",
      act: "open",
      label: "Home security could not be read. Open the Home security card on the Box tab",
    };
  }
  const kind = stateOf(data);
  const scan = agoText(data.lastScan, now);
  const line = tileText(data);
  // A failed refresh over a cached answer says so, in the tile's words, and is never neutral.
  const sub = [firewallShort(data), scan ? `scan ${scan}` : "no scan yet", error ? "last answer" : ""]
    .filter(Boolean)
    .join(" · ");
  const act: ButtonAct = data.alerts > 0 && action !== "open" ? action : "open";
  const doing =
    act === "investigate"
      ? "Investigate: open one chat on every open home alert"
      : act === "chat"
        ? "Open the chat that is looking into the home alerts"
        : "Open the Home security card on the Box tab";
  const tone = error && toneOf(kind) === "ok" ? "warn" : toneOf(kind);
  return { line, sub, tone, act, label: `${line}, ${sub}. ${doing}` };
}

const ACT_WORDS: Record<ButtonAct, string> = { investigate: "Investigate", chat: "Open chat", open: "" };

/** The button's frame; fillHomeButton writes its words. Built once so a redraw keeps the focus on it. */
export function homeButton(): HTMLButtonElement {
  return el(
    "button",
    { type: "button", class: "hs-btn" },
    el("span", { class: "hs-btn-ico", "aria-hidden": "true" }, shieldCheckIcon()),
    el("span", { class: "hs-btn-text" }, el("span", { class: "hs-btn-line" }), el("span", { class: "hs-btn-sub" })),
    el("span", { class: "hs-btn-act" }, el("span", { class: "hs-btn-act-w" }), chevronRightIcon(14)),
  );
}

/** Write *view* into a homeButton, changing only what differs. */
export function fillHomeButton(node: HTMLElement, view: HomeButtonView): void {
  const set = (selector: string, text: string) => {
    const part = node.querySelector<HTMLElement>(selector);
    if (part && part.textContent !== text) part.textContent = text;
  };
  set(".hs-btn-line", view.line);
  set(".hs-btn-sub", view.sub);
  set(".hs-btn-act-w", ACT_WORDS[view.act]);
  if (node.dataset.tone !== view.tone) node.dataset.tone = view.tone;
  if (node.dataset.act !== view.act) node.dataset.act = view.act;
  if (node.title !== view.label) node.title = view.label;
  if (node.getAttribute("aria-label") !== view.label) node.setAttribute("aria-label", view.label);
}

let timer: ReturnType<typeof setTimeout> | null = null;
let onFocus: (() => void) | null = null;
let generation = 0;
/** The card's newest answer and failure, for the Overview's button (wall.ts reads it on every tile change). */
let latest: { data: HomeSecurityStatus | null; error: unknown } = { data: null, error: null };

/** What the card last read: the newest good answer (or null) and the newest failure (or null). */
export function homeSecurityState(): Readonly<{ data: HomeSecurityStatus | null; error: unknown }> {
  return latest;
}

/** For tests: set what the card last read. */
export function setHomeSecurityState(data: HomeSecurityStatus | null, error: unknown = null): void {
  latest = { data, error };
}

let stopAttention: (() => void) | null = null;

/** Read and draw the band *root* (holding the section and the state line) and keep it fresh. */
export function activateHomeSecurity(context: ExtensionContext, root: HTMLElement): void {
  const body = root.querySelector<HTMLElement>(".hs-body");
  const words = root.querySelector<HTMLElement>(".band-st");
  // A change of state is said; the same words are never written twice (setBandState).
  words?.setAttribute("aria-live", "polite");
  if (!body) throw new Error("Home security section is missing");
  const mine = ++generation;
  const live = () => generation === mine;
  if (onFocus) {
    window.removeEventListener("focus", onFocus);
    document.removeEventListener("visibilitychange", onFocus);
  }
  let data: HomeSecurityStatus | null = null;
  let at = 0;
  let error: unknown = null;
  let reading: Promise<void> | null = null;
  let adminSince = 0;
  const draw = () => {
    if (!live()) return;
    latest = { data, error };
    renderHomeSecurity(body, words, data, error, Date.now(), at);
    const tile = homeSecurityTile(data, error);
    setTile(error && data ? staleTile(tile, error) : tile, at || undefined);
  };
  const refresh = (): Promise<void> => {
    if (reading) return reading;
    // After admin_only (card off, or not an admin) look again only every ADMIN_RECHECK_MS.
    if (error && isAdminOnly(error) && Date.now() - adminSince < ADMIN_RECHECK_MS) {
      return Promise.resolve();
    }
    reading = fetchHomeSecurity(context)
      .then(
        (next) => {
          data = next;
          at = Date.now();
          error = null;
        },
        (failure: unknown) => {
          error = failure;
          if (isAdminOnly(failure)) adminSince = Date.now();
        },
      )
      .then(() => {
        if (!live()) return;
        draw();
        if (timer) clearTimeout(timer);
        timer = setTimeout(
          () => {
            if (live() && document.visibilityState === "visible") void refresh();
          },
          error && isAdminOnly(error) ? ADMIN_RECHECK_MS : POLL_MS,
        );
      })
      .finally(() => {
        reading = null;
      });
    return reading;
  };
  draw();
  void refresh();
  // The Needs you list may come after this card's own read; its item names the alert.
  stopAttention?.();
  stopAttention = onAttention(() => {
    if (live()) renderHomeSecurity(body, words, data, error, Date.now(), at);
  });
  registerRefresh("homesecurity", () => (live() ? refresh() : undefined));
  onFocus = () => {
    if (document.visibilityState === "visible") void refresh();
  };
  window.addEventListener("focus", onFocus);
  document.addEventListener("visibilitychange", onFocus);
}

export function deactivateHomeSecurity(): void {
  generation++;
  latest = { data: null, error: null };
  if (timer) clearTimeout(timer);
  timer = null;
  stopAttention?.();
  stopAttention = null;
  if (onFocus) {
    window.removeEventListener("focus", onFocus);
    document.removeEventListener("visibilitychange", onFocus);
  }
  onFocus = null;
}
