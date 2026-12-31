// The Admin Center's Key Vault card (2026-10-23, the concept the owner approved
// that day): every secret in both vaults, the box's (`AE_VAULT_NAME`) and
// the website's, by name. Names and dates only: the server answers from
// the box's daily reading (`GET /v1/ae/vault`, ae_omni_policies/
// vault_inventory.py, admins only) and never sees a value.
//
// Why: the Box health card answers "does this box have what it needs" for the
// 17 keys the box pulls. The other 90-odd secrets had no view at all, two of
// them live in both vaults and must be rotated twice, and only 2 of 103 carry
// an expiry, so "not changed in 180 days" is the signal that matters today.
//
// Layout, top to bottom (2026-12-23, the Cloud tab as three bands): the state in words in the band's name column;
// four bars by the last change (vaultAges.ts), each a button that opens the list with just those secrets; a line
// for what ran out or soon will; the vault switch and "Show all 103", which opens a search box, filter chips (All,
// On box, Both vaults, No expiry, 180d+) and the secrets grouped by the first word of their name.
// Groups start folded; a search opens every group with a match. Each row has
// its On box and Both vaults badges, its expiry (with "from Entra" or "from
// GitHub" when the issuer's date is the earlier), when it last changed, and
// an Edit link to its Key Vault page.
//
// The chosen vault and whether the list is open are remembered per user in
// the SDK's `storage.user` (key `vault.view`), the way sections.ts and
// boardLayout.ts remember theirs: the page runs in an opaque-origin frame,
// where localStorage throws. Every read and write is wrapped, so the card
// works the same without it.
//
// The card hands the page its Key Vault tile (tiles.ts): "103 + 10", amber
// when a secret has expired, expires inside 60 days or has two copies that
// changed apart. It reads on activate and on focus; the reading changes once
// a day, so no timer reads it; one only turns the state words when a failed read has left the answer old.
//
// Owners (2026-10-23, secret expiry alerts): every secret can have an owner,
// an OmniGent user, so the server's 30 day, 7 day and expired alerts reach the
// person who rotates it; a secret with no owner alerts the box owner. Rows
// carry the owner's initials (a dashed "?" for none), the chips gain
// one per owner plus "No owner", and a click on a row opens a strip under it
// with an owner select and the Edit link. A group header's "Set owner for all
// N" sets every secret in the group at once. People come from the server's
// admin-only users list, read the first time a select opens; when it fails or
// is empty the select still offers the owners already set, so nobody's
// address is ever typed into the page. The pickers hide when the server cannot
// save owners (`owners_editable` false). The tile adds when the next alarm
// rings and how many secrets have no owner, so the gaps close over time.

import type { ExtensionContext } from "@omnigent/extension-sdk";
import {
  AeRequestError,
  describeError,
  fetchVault,
  fetchVaultPeople,
  setVaultOwner,
  type VaultInventory,
  type VaultSecret,
  type VaultView,
} from "./api";
import { liveNeedsLink } from "./attentionStore";
import { type BandWords, notRefreshed, setBandState } from "./board";
import { el, focusedControl, notice, replaceChildren, restoreFocus } from "./dom";
import { fromText, shortDay } from "./secrets";
import { chevronIcon, chevronRightIcon, pencilIcon, searchIcon, serverIcon } from "./icons";
import { registerRefresh, serverOld, setTile, staleTile, type Tile } from "./tiles";
import { type AgeId, ageBars, ageOf, AGES, dueLine } from "./vaultAges";

export const VIEW_KEY = "vault.view";

/** The chips; an owner's chip is "owner:<id>" and "nobody" is No owner (2026-10-23). */
export type Filter = "all" | "box" | "both" | "none" | "nobody" | RangeId | `owner:${string}`;

/** What a bar or the line of what runs out shows: an age, or "due" for expired and soon. */
export type RangeId = AgeId | "due";

const isRange = (filter: Filter): boolean => filter === "due" || AGES.some(({ id }) => id === filter);

export const FILTERS: ReadonlyArray<{ id: Filter; label: string }> = [
  { id: "all", label: "All" },
  { id: "box", label: "On box" },
  { id: "both", label: "Both vaults" },
  { id: "none", label: "No expiry" },
  { id: "old", label: "180d+" },
];

export const NO_OWNER = "No owner (alerts go to the box owner)";

// ── words ───────────────────────────────────────────────────────────────────

/** An owner id's local part in words: "owner.person@..." is "Owner Person". */
export function ownerName(id: string): string {
  const words = (id.split("@")[0] ?? "").split(/[._+-]+/).filter(Boolean);
  if (!words.length) return id;
  return words.map((word) => word[0]!.toUpperCase() + word.slice(1)).join(" ");
}

/** The avatar's letters: "owner.person" is "OP"; a one-word name gives one letter. */
export function ownerInitials(id: string): string {
  const words = ownerName(id).split(" ");
  const last = words.length > 1 ? (words[words.length - 1]![0] ?? "") : "";
  return `${words[0]?.[0] ?? "?"}${last}`.toUpperCase();
}

/** A stable hue per owner, so one person keeps one colour on every row and every load. */
export function ownerHue(id: string): number {
  let hash = 0;
  for (const ch of id.toLowerCase()) hash = (hash * 31 + ch.charCodeAt(0)) >>> 0;
  return hash % 360;
}

/** "Mar 24" in the browser's clock. */
function monthDay(at: Date): string {
  return at.toLocaleDateString("en-US", { month: "short", day: "numeric" });
}

/** "alarm Mar 24, 9:00 AM" in the browser's clock; null without an alarm or with a bad date. */
export function alarmWords(iso: string | null | undefined): string | null {
  if (!iso) return null;
  const at = new Date(iso);
  if (Number.isNaN(at.getTime())) return null;
  // ICU puts a narrow no-break space before AM; a plain one reads and tests the same.
  const time = at.toLocaleTimeString("en-US", { hour: "numeric", minute: "2-digit" }).replace(/\s/g, " ");
  return `alarm ${monthDay(at)}, ${time}`;
}

/** Whether the server sends owners: a server older than them leaves `owner` off every row. */
export function hasOwners(view: VaultView): boolean {
  return view.secrets.some((row) => row.owner !== undefined);
}

/** One chip per owner present, most secrets first, then "No owner"; none from an older server. */
export function ownerFilters(view: VaultView): Array<{ id: Filter; label: string; owner: string | null }> {
  if (!hasOwners(view)) return [];
  const counts = new Map<string, number>();
  for (const row of view.secrets) {
    if (row.owner) counts.set(row.owner, (counts.get(row.owner) ?? 0) + 1);
  }
  const people = [...counts.keys()].sort(
    (a, b) => counts.get(b)! - counts.get(a)! || ownerName(a).localeCompare(ownerName(b)),
  );
  return [
    ...people.map((id) => ({ id: `owner:${id}` as Filter, label: ownerName(id).split(" ")[0]!, owner: id })),
    { id: "nobody", label: "No owner", owner: null },
  ];
}

export function matches(row: VaultSecret, filter: Filter, query: string): boolean {
  const q = query.trim().toLowerCase();
  if (q && !row.name.toLowerCase().includes(q) && !(row.box_key ?? "").toLowerCase().includes(q)) {
    return false;
  }
  switch (filter) {
    case "box":
      return row.on_box;
    case "both":
      return row.both_vaults;
    case "none":
      return row.expiry_state === "none";
    case "old":
      return row.untouched;
    case "age-30":
    case "age-91":
    case "age-179":
      return ageOf(row) === filter;
    case "due":
      return row.expiry_state === "expired" || row.expiry_state === "soon";
    case "nobody":
      return row.owner === null;
    default:
      return filter.startsWith("owner:") ? row.owner === filter.slice("owner:".length) : true;
  }
}

/** Where a row sorts under *filter*, smallest first: the oldest, or the soonest to end; null keeps today's order. */
function rank(filter: Filter): ((row: VaultSecret) => number) | null {
  if (filter === "due") return (row) => Date.parse(row.expires ?? "") || Infinity;
  return isRange(filter) ? (row) => -(row.updated_days ?? Infinity) : null;
}

const ascending = (a: number, b: number): number => (a < b ? -1 : a > b ? 1 : 0);

export function filterCount(view: VaultView, filter: Filter): number {
  return view.secrets.filter((row) => matches(row, filter, "")).length;
}

/** A row's expiry: "no expiry", "2028-10-23 · 730d", "expired 2026-10-01". */
export function expiryWords(row: VaultSecret): string {
  const date = (row.expires ?? "").slice(0, 10);
  switch (row.expiry_state) {
    case "none":
      return "no expiry";
    case "expired":
      return `expired ${date}`;
    case "ok":
    case "soon":
      return `${date} · ${row.days_left ?? 0}d`;
    default:
      return "expiry not read";
  }
}

/** "from Entra", "from Entra, latest of 2", "from GitHub" (the same words as the box rows). */
export function fromWords(row: VaultSecret): string | null {
  return fromText(row);
}

/** Whether a vault needs a look: an expiry passed or inside 60 days, or a two-vault copy out of step. */
export function vaultNeedsLook(view: VaultView): boolean {
  return (
    view.counts.expired > 0 ||
    view.counts.soon > 0 ||
    view.needs_you.some((need) => need.kind === "both" || need.kind === "disabled")
  );
}

/** How many needs the card's answer carries per vault (vault_inventory.py NEEDS_YOU_SHOWN). */
const NEEDS_YOU_SHOWN = 6;

/** The names with this expiry state: a secret held in both vaults is one secret to renew. */
function expiryNames(inventory: VaultInventory, state: "expired" | "soon"): Set<string> {
  return new Set(inventory.vaults.flatMap((v) => v.secrets.filter((row) => row.expiry_state === state).map((row) => row.name)));
}

/** Expired and soon-expired counts by name; a name in both lists counts as expired only. */
function expiryCounts(inventory: VaultInventory): { expired: number; soon: number } {
  const gone = expiryNames(inventory, "expired");
  return { expired: gone.size, soon: [...expiryNames(inventory, "soon")].filter((name) => !gone.has(name)).length };
}

/** The names with a need of these kinds: a pair apart in both vaults is one secret. */
function needNames(inventory: VaultInventory, ...kinds: string[]): Set<string> {
  return new Set(inventory.vaults.flatMap((v) => v.needs_you.filter((need) => kinds.includes(need.kind)).map((need) => need.name)));
}

/**
 * The vaults whose cut list may hide a check. The server ranks expired, soon, disabled, both,
 * untouched, so a list that reaches untouched hides none.
 */
function cutViews(inventory: VaultInventory): VaultView[] {
  return inventory.vaults.filter(
    (v) =>
      v.needs_you.length >= NEEDS_YOU_SHOWN &&
      v.needs_you_total > v.needs_you.length &&
      !v.needs_you.some((need) => need.kind === "untouched"),
  );
}

/**
 * Secrets across the vaults whose copies changed apart or that are disabled yet in use, as
 * words ("4", or "6+"), or null when there are none. The card's answer carries only the first
 * NEEDS_YOU_SHOWN needs, worst first (expired, soon, disabled, both, untouched), so when a
 * vault's list was cut and holds no untouched need, more checks may sit past the cut and the
 * count gets a "+" (2026-11-07, "6 to check" read as exact with seven disabled).
 */
function vaultChecks(inventory: VaultInventory): string | null {
  const n = needNames(inventory, "both", "disabled").size;
  const more = cutViews(inventory).length > 0;
  // With none shown there is nothing to claim: the cut list is all expired or expiring, which
  // the note already leads with.
  if (n === 0) return null;
  return more ? `${n}+` : String(n);
}

/**
 * The status pill's words for the vault (2026-11-06): the reason it needs a
 * look, so an amber pill never reads "0 expiring" when the cause is a secret
 * whose copies changed apart, a disabled secret still in use, or an old reading.
 */
function vaultBrief(inventory: VaultInventory, expiring: number): string {
  if (expiring > 0) return `${expiring} expiring`;
  const checks = vaultChecks(inventory);
  if (checks) return `${checks} ${checks === "1" ? "secret" : "secrets"} to check`;
  if (inventory.stale) return "vault reading old";
  return "0 expiring";
}

const VAULT_UNSET_NOTE = "vault not configured (AE_VAULT_NAME)";

/**
 * The Key Vault tile: each vault's count, the expiring and untouched totals.
 * Since 2026-10-23 it also says when the next expiry alarm rings and how many
 * secrets have no owner; those words take the untouched count's place, which
 * moves to the tooltip, so the note stays one line.
 */
export function vaultTile(inventory: VaultInventory | null, error: unknown): Tile {
  if (!inventory) {
    const forbidden = error instanceof AeRequestError && error.status === 403;
    return {
      id: "vault",
      value: forbidden ? "Admins" : error ? "Unknown" : "Reading...",
      note: forbidden ? "admins only" : error ? "could not be read" : "",
      health: error && !forbidden ? "attention" : "idle",
    };
  }
  if (!inventory.vaults.length && inventory.configured === false) {
    // Not configured is not a fault: idle, and the card leaves the board (2026-11-06).
    return { id: "vault", value: "Not set up", summary: "Not set up", note: VAULT_UNSET_NOTE, health: "idle", notSetUp: true };
  }
  if (!inventory.vaults.length) {
    const note = "the box has not reported";
    return { id: "vault", value: "Not read", note, health: "attention" };
  }
  const { expired, soon } = expiryCounts(inventory);
  const expiring = expired + soon;
  const old = inventory.vaults.reduce((n, v) => n + v.counts.untouched, 0);
  const value = inventory.vaults.map((v) => String(v.count)).join(" + ");
  const look = inventory.vaults.some(vaultNeedsLook) || inventory.stale;
  const noOwner = inventory.vaults.reduce((n, v) => n + (v.counts.no_owner ?? 0), 0);
  const next = inventory.alerts?.next ? new Date(inventory.alerts.next.alarm_at) : null;
  const checks = vaultChecks(inventory);
  const lead = checks ? [`${checks} to check`] : [];
  const extras = [
    next && !Number.isNaN(next.getTime()) ? `alarm set ${monthDay(next)}` : null,
    noOwner > 0 ? `${noOwner} ${noOwner === 1 ? "has" : "have"} no owner` : null,
  ].filter((words): words is string => words !== null);
  const counts = inventory.vaults.map((v) => `${v.vault}: ${v.count}`).join(", ");
  return {
    id: "vault",
    value,
    summary: `${value} vault secrets`,
    brief: vaultBrief(inventory, expiring),
    note: extras.length
      ? [...lead, `${expiring} expiring`, ...extras].join(" · ")
      : [...lead, `${expiring} expiring, ${old} untouched 180d+`].join(" · "),
    health: look ? "attention" : "ok",
    title: extras.length ? `${counts}; ${old} untouched 180d+` : counts,
  };
}

/** How long a failed read may stand before its answer counts as old (nothing polls the vault). */
const STALE_POLL_MS = 60_000;

/** The band's state in words, for every vault. */
export function vaultWords(inventory: VaultInventory | null, error: unknown): BandWords {
  if (!inventory) {
    if (!error) return { text: "Reading...", tone: "idle" };
    return error instanceof AeRequestError && error.status === 403
      ? { text: "Admins only", tone: "idle" }
      : { text: "Could not be read", short: "Not read", tone: "warn" };
  }
  const { vaults } = inventory;
  if (!vaults.length) {
    return inventory.configured === false
      ? { text: "Not set up", tone: "idle" }
      : { text: "Not read yet", tone: "warn" };
  }
  const title = inventory.read_at ? `Read ${new Date(inventory.read_at).toLocaleString([], { dateStyle: "medium", timeStyle: "short" })}` : undefined;
  const sum = (count: (view: VaultView) => number) => vaults.reduce((total, view) => total + count(view), 0);
  const { expired, soon } = expiryCounts(inventory);
  const unread = sum((view) => view.secrets.filter((row) => row.expiry_state === "unknown").length);
  // The server's needs: a disabled secret the box still uses, and two copies that changed apart. Its list is
  // cut after a few, so a count that may be short gets a "+". A shown "both" row means every
  // disabled one ahead of it is shown too.
  const [disabled, apart] = [needNames(inventory, "disabled").size, needNames(inventory, "both").size];
  const cut = cutViews(inventory);
  const disabledMore = cut.some((v) => !v.needs_you.some((need) => need.kind === "both")) ? "+" : "";
  const apartMore = cut.length ? "+" : "";
  // Worst first.
  const troubles = [
    expired ? `${expired} expired` : "",
    soon ? `${soon} ${soon === 1 ? "expires" : "expire"} soon` : "",
    disabled ? `${disabled}${disabledMore} disabled and in use` : "",
    apart ? `${apart}${apartMore} to rotate in both vaults` : "",
    inventory.alerts?.on && inventory.alerts.last_error ? "expiry alerts failed" : "",
  ].filter(Boolean);
  if (troubles.length) {
    const text = troubles.join(", ");
    return {
      text: text[0]!.toUpperCase() + text.slice(1),
      tone: expired ? "err" : "warn",
      title,
    };
  }
  // From an old or partial reading "nothing" would be a guess.
  if (inventory.stale) return { text: "Reading is old", tone: "warn", title };
  if (vaults.some((view) => view.read_from)) return { text: "Partly read", tone: "warn", title };
  if (unread) return { text: `${unread} end ${unread === 1 ? "date" : "dates"} not read`, tone: "idle", title };
  return { text: "Nothing expires soon", tone: "ok", title };
}

// ── remembered view ─────────────────────────────────────────────────────────

interface Remembered {
  vault: string | null;
  open: boolean;
}

let remembered: Remembered = { vault: null, open: false };
let persist: (() => void) | null = null;

/** Read the remembered vault and list state; the defaults without it. */
export async function loadVaultView(context: ExtensionContext): Promise<void> {
  persist = () => {
    try {
      context.storage.user.set(VIEW_KEY, remembered).catch(() => {
        // storage.user unavailable: kept in memory until the page closes.
      });
    } catch {
      // The same, refused before a promise was made.
    }
  };
  try {
    const found = await context.storage.user.get<unknown>(VIEW_KEY);
    if (found && typeof found === "object" && !Array.isArray(found)) {
      const { vault, open } = found as { vault?: unknown; open?: unknown };
      remembered = {
        vault: typeof vault === "string" ? vault : remembered.vault,
        open: typeof open === "boolean" ? open : remembered.open,
      };
    }
  } catch {
    // Same as a failed write: the defaults.
  }
}

function remember(next: Partial<Remembered>): void {
  remembered = { ...remembered, ...next };
  persist?.();
}

/** For tests: forget the remembered view. */
export function resetVaultView(): void {
  remembered = { vault: null, open: false };
  persist = null;
}

// ── the card ────────────────────────────────────────────────────────────────

interface State {
  inventory: VaultInventory | null;
  error: unknown;
  at: number;
  filter: Filter;
  query: string;
  /** Groups the owner opened, per vault ("vault/group"). */
  openGroups: Set<string>;
  /** Groups the owner folded while a search or filter opens every match; cleared when it changes. */
  closedGroups: Set<string>;
  /** The open owner strip: "row:vault/name" under a row, "group:vault/group" under a group header. */
  picker: string | null;
  /** Whether a save is in flight, and the last save's error for the open strip. */
  saving: boolean;
  saveError: string | null;
  /** OmniGent users, read the first time a strip opens; null until then or after a failure. */
  people: string[] | null;
  peopleState: "unread" | "reading" | "read" | "failed";
  /** What a strip calls: activateVault fills it, since only it holds the context. */
  act: { save: (vault: string, names: string[], owner: string | null) => void; people: () => void } | null;
}

interface Parts {
  root: HTMLElement;
  status: HTMLElement;
  tabs: HTMLElement;
  ages: HTMLElement;
  due: HTMLElement;
  range: HTMLElement;
  toggle: HTMLButtonElement;
  list: HTMLElement;
  search: HTMLInputElement;
  chips: HTMLElement;
  groups: HTMLElement;
  refreshed: HTMLElement;
  /** The band's state line, when the section is in one. */
  words: HTMLElement | null;
}

function safeEdit(url: string, name: string): HTMLElement | null {
  if (!url.startsWith("https://")) return null;
  return el(
    "a",
    {
      class: "vault-edit",
      "data-place": "Key Vault",
      href: url,
      target: "_blank",
      rel: "noopener noreferrer",
      "aria-label": `Edit ${name} in Key Vault`,
      title: "Edit in Key Vault",
    },
    pencilIcon(),
  );
}

function chosen(inventory: VaultInventory): VaultView | null {
  return (
    inventory.vaults.find((v) => v.vault === remembered.vault) ??
    inventory.vaults.find((v) => v.vault === inventory.box_vault) ??
    inventory.vaults[0] ??
    null
  );
}

/** The owner's initials on their own colour, or a dashed "?" for no owner. */
function avatar(owner: string | null, attrs: Record<string, string> = {}, tag: "span" | "button" = "span"): HTMLElement {
  const who = owner ? ownerName(owner) : NO_OWNER;
  const node = el(
    tag,
    {
      role: tag === "span" ? "img" : undefined,
      "aria-label": `Owner: ${who}`,
      title: who,
      ...attrs,
      class: `vault-owner${owner ? "" : " is-none"}${attrs.class ? ` ${attrs.class}` : ""}`,
      "data-owner": owner ?? "",
    },
    owner ? ownerInitials(owner) : "?",
  );
  // A custom property through the CSSOM, the way header.ts sets its bar.
  if (owner) node.style.setProperty("--owner-hue", String(ownerHue(owner)));
  return node;
}

/** How a row's owner shows: read-only, or a button that opens its strip. */
interface RowOwner {
  editable: boolean;
  open: boolean;
  toggle: () => void;
}

function vaultRow(row: VaultSecret, owner?: RowOwner): HTMLElement {
  const from = fromWords(row);
  let badge: HTMLElement | null = null;
  if (row.owner !== undefined) {
    const who = row.owner ? ownerName(row.owner) : "no owner";
    badge = owner?.editable
      ? avatar(
          row.owner,
          {
            type: "button",
            class: "vault-owner-btn",
            "aria-expanded": String(owner.open),
            "aria-label": `Owner of ${row.name}: ${who}. Change owner`,
          },
          "button",
        )
      : avatar(row.owner);
  }
  const node = el(
    "li",
    {
      class:
        `vault-row expiry-${row.expiry_state}${row.enabled ? "" : " vault-disabled"}` +
        `${owner?.editable ? " is-pickable" : ""}${owner?.open ? " is-picking" : ""}`,
      "data-name": row.name,
    },
    el(
      "div",
      { class: "vault-row-main" },
      el("code", { class: "vault-name", title: row.box_key ? `On the box as ${row.box_key}` : undefined }, row.name),
      el(
        "span",
        { class: "vault-badges" },
        row.on_box ? el("span", { class: "vault-badge badge-box" }, serverIcon(), "On box") : null,
        row.both_vaults ? el("span", { class: "vault-badge badge-both" }, "Both vaults") : null,
        row.enabled ? null : el("span", { class: "vault-badge badge-off" }, "Disabled"),
      ),
    ),
    el(
      "div",
      { class: "vault-row-facts" },
      el(
        "span",
        { class: `vault-expiry state-${row.expiry_state}` },
        expiryWords(row),
        from ? el("span", { class: "secret-from" }, ` ${from}`) : null,
      ),
      row.updated_days != null
        ? el(
            "span",
            {
              class: `vault-changed${row.untouched ? " secret-old" : ""}`,
              title: row.updated ? `Changed ${row.updated.slice(0, 10)}` : undefined,
            },
            row.updated_days === 0 ? "changed today" : `${row.updated_days}d ago`,
          )
        : null,
      safeEdit(row.edit_url, row.name),
      badge,
    ),
  );
  if (owner?.editable) {
    // The whole row opens the strip for a mouse; the avatar button is the keyboard's way in.
    node.addEventListener("click", (event) => {
      const target = event.target as Element | null;
      if (target?.closest("a") || (target?.closest("button") && target.closest("button") !== badge)) return;
      owner.toggle();
    });
  }
  return node;
}

/** Everyone the select offers: the users list, plus every owner already set, by name. */
function peopleFor(state: State, current: string | null): string[] {
  const ids = new Set(state.people ?? []);
  for (const v of state.inventory?.vaults ?? []) {
    for (const row of v.secrets) if (row.owner) ids.add(row.owner);
  }
  if (current) ids.add(current);
  return [...ids].sort((a, b) => ownerName(a).localeCompare(ownerName(b)) || a.localeCompare(b));
}

const MIXED = "mixed";

/**
 * The owner strip under a row, or under a group header for "Set owner for
 * all N": a select that saves on change, the row's Edit link, and one status
 * line (saving, the last save's error, or a missing people list).
 */
function ownerStrip(
  state: State,
  vault: string,
  names: string[],
  current: string | null | typeof MIXED,
  edit: VaultSecret | null,
): HTMLElement {
  const select = el(
    "select",
    { class: "vault-owner-select", "aria-label": names.length > 1 ? `Owner for all ${names.length}` : "Owner" },
    current === MIXED ? el("option", { value: MIXED, disabled: true, selected: true }, "Mixed owners") : null,
    el("option", { value: "", selected: current === null }, NO_OWNER),
    ...peopleFor(state, current === MIXED ? null : current).map((id) =>
      el("option", { value: id, title: id, selected: id === current }, ownerName(id)),
    ),
  );
  select.disabled = state.saving;
  select.addEventListener("change", () => {
    state.act?.save(vault, names, select.value === "" ? null : select.value);
  });
  const status = state.saving
    ? el("span", { class: "meta vault-owner-status" }, "Saving...")
    : state.saveError
      ? el("span", { class: "vault-owner-status vault-owner-error", role: "alert" }, state.saveError)
      : state.peopleState === "failed" || (state.peopleState === "read" && !state.people?.length)
        ? el("span", { class: "meta vault-owner-status" }, "No people list from the server; showing the owners already set.")
        : null;
  const link = (url: string | undefined, text: string, title?: string) =>
    url?.startsWith("https://")
      ? el(
          "a",
          {
            class: "vault-detail-link",
            "data-place": text === "Rotate" ? "the Rotate page" : "Key Vault",
            href: url,
            target: "_blank",
            rel: "noopener noreferrer",
            title,
          },
          text === "Rotate" ? null : pencilIcon(),
          text,
        )
      : null;
  return el(
    "div",
    { class: "vault-detail" },
    el("label", { class: "vault-owner-pick" }, el("span", { class: "vault-owner-l" }, "Owner"), select),
    edit ? link(edit.edit_url, "Edit in Key Vault") : null,
    // Rotate shows only when it goes somewhere else: the issuer's page, not the vault's own.
    edit && edit.rotate_url && edit.rotate_url !== edit.edit_url
      ? link(edit.rotate_url, "Rotate", edit.rotate_hint ?? undefined)
      : null,
    status,
  );
}

function drawTabs(parts: Parts, state: State, inventory: VaultInventory, view: VaultView): void {
  const focused = focusedControl(parts.tabs);
  // One vault has nothing to switch to.
  parts.tabs.hidden = inventory.vaults.length < 2;
  replaceChildren(
    parts.tabs,
    inventory.vaults.map((v) => {
      const tab = el(
        "button",
        {
          type: "button",
          class: `vault-tab${v.vault === view.vault ? " is-on" : ""}`,
          "aria-pressed": String(v.vault === view.vault),
          "data-vault": v.vault,
          "data-focus-key": `tab:${v.vault}`,
          title: `${v.vault}, ${v.count} ${v.count === 1 ? "secret" : "secrets"}`,
        },
        v.vault,
      );
      tab.addEventListener("click", () => {
        if (v.vault === view.vault) return;
        remember({ vault: v.vault });
        state.picker = null;
        // A bar or the line chose it for the other vault's secrets.
        if (isRange(state.filter)) state.filter = "all";
        draw(parts, state);
      });
      return tab;
    }),
  );
  restoreFocus(parts.tabs, focused);
}

/** Open the list with just the secrets of one bar or of the line, or with all again; the focus goes along. */
function showRange(parts: Parts, state: State, view: VaultView, filter: RangeId | "all"): void {
  state.filter = filter;
  state.query = "";
  parts.search.value = "";
  state.closedGroups.clear();
  if (!remembered.open) remember({ open: true });
  applyOpen(parts, view);
  drawList(parts, state, view);
  const target = filter === "all" ? parts.search : parts.range.querySelector("button");
  target?.focus({ preventScroll: true });
  // The list opens under the bars, which on a phone is under the fold.
  if (filter !== "all") parts.range.scrollIntoView?.({ block: "nearest" });
}

/** The bars and the line of what ran out or soon will. */
function drawAges(parts: Parts, state: State, view: VaultView): void {
  const focused = focusedControl(parts.ages);
  const on = remembered.open ? state.filter : null;
  replaceChildren(parts.ages, [
    el("p", { class: "va-intro" }, `When each of the ${view.secrets.length} secrets was last changed. Press a line to see them.`),
    ...ageBars(view, on, (id) => showRange(parts, state, view, id)),
  ]);
  restoreFocus(parts.ages, focused);
  // A bar that fell to 0 is no button: the focus goes to the next one that is, else to the list's own button.
  const lost = AGES.findIndex(({ id }) => id === focused?.key);
  if (lost >= 0 && !parts.ages.contains(document.activeElement)) {
    const next = AGES.slice(lost + 1)
      .map(({ id }) => parts.ages.querySelector<HTMLElement>(`button[data-age="${id}"]`))
      .find(Boolean);
    (next ?? parts.toggle).focus({ preventScroll: true });
  }
}

function drawDue(parts: Parts, state: State, inventory: VaultInventory, view: VaultView): void {
  const due = dueLine(inventory.vaults, view.vault);
  const focused = focusedControl(parts.due);
  let line: HTMLElement | null = null;
  if (due) {
    line = el(
      "button",
      { type: "button", class: "va-due", "data-focus-key": "due", title: alarmWords(due.row.alert?.alarm_at) ?? undefined },
      el("span", {}, el("b", { "data-tone": due.tone }, due.first), due.rest),
      chevronRightIcon(16),
    );
    line.addEventListener("click", () => {
      let target = view;
      // The shown vault has none of them: go to the one with the first.
      if (!view.secrets.some((row) => matches(row, "due", ""))) {
        target = inventory.vaults.find((v) => v.vault === due.vault) ?? view;
        remember({ vault: target.vault });
        state.picker = null;
        drawTabs(parts, state, inventory, target);
        drawDue(parts, state, inventory, target);
      }
      showRange(parts, state, target, "due");
    });
  }
  replaceChildren(parts.due, [line, liveNeedsLink("vault")]);
  restoreFocus(parts.due, focused);
  // Nothing runs out any more: the focus goes to the list's own button, as for a bar that fell to 0.
  if (focused?.key === "due" && !line) parts.toggle.focus({ preventScroll: true });
}

/** Which bar's secrets the list shows, with the way back to all of them. */
function drawRange(parts: Parts, state: State, view: VaultView): void {
  const age = AGES.find(({ id }) => id === state.filter);
  const words = age
    ? `Only secrets last changed ${age.days}`
    : state.filter === "due"
      ? "Only secrets that ran out or end within 60 days"
      : null;
  parts.range.hidden = !words;
  const shown = words ? state.filter : "";
  if (parts.range.dataset.age === shown) return;
  parts.range.dataset.age = shown;
  const clear = el("button", { type: "button", class: "btn btn-quiet va-clear" }, "Show all secrets");
  clear.addEventListener("click", () => {
    const now = state.inventory ? chosen(state.inventory) : view;
    if (now) showRange(parts, state, now, "all");
  });
  replaceChildren(parts.range, words ? [el("span", {}, words), clear] : []);
}

function drawList(parts: Parts, state: State, view: VaultView): void {
  const owners = ownerFilters(view);
  // An owner's chip goes when their last secret moves to someone else, or on another vault.
  if (state.filter.startsWith("owner:") && !owners.some((chip) => chip.id === state.filter)) {
    state.filter = "all";
  }
  const focused = focusedControl(parts.list);
  drawAges(parts, state, view);
  drawRange(parts, state, view);
  const editable = state.inventory?.owners_editable !== false && hasOwners(view);
  const chips: Array<{ id: Filter; label: string; owner?: string | null }> = [...FILTERS, ...owners];
  replaceChildren(
    parts.chips,
    chips.map(({ id, label, owner }) => {
      const chip = el(
        "button",
        {
          type: "button",
          class: `vault-chip${state.filter === id ? " is-on" : ""}${owner !== undefined ? " vault-chip-owner" : ""}`,
          "aria-pressed": String(state.filter === id),
          "data-filter": id,
          "data-focus-key": `chip:${id}`,
        },
        owner !== undefined ? avatar(owner, { "aria-hidden": "true", role: "presentation" }) : null,
        label,
        el("span", { class: "vault-chip-n" }, String(filterCount(view, id))),
      );
      chip.addEventListener("click", () => {
        state.filter = id;
        state.closedGroups.clear();
        drawList(parts, state, view);
      });
      return chip;
    }),
  );
  const searching = state.query.trim() !== "" || state.filter !== "all";
  const by = rank(state.filter);
  const shown = view.groups.map((group) => {
    const rows = view.secrets.filter(
      (row) => row.group === group.id && matches(row, state.filter, state.query),
    );
    if (by) rows.sort((a, b) => ascending(by(a), by(b)));
    return { group, rows };
  });
  // Under a bar or the line, the group with the first row comes first.
  if (by) shown.sort((a, b) => ascending(a.rows[0] ? by(a.rows[0]) : Infinity, b.rows[0] ? by(b.rows[0]) : Infinity));
  const groups = shown.flatMap(({ group, rows }) => {
    if (!rows.length) return [];
    const key = `${view.vault}/${group.id}`;
    const open = searching ? !state.closedGroups.has(key) : state.openGroups.has(key);
    const head = el(
      "button",
      {
        type: "button",
        class: "vault-group-head",
        "aria-expanded": String(open),
        "data-group": group.id,
        "data-focus-key": `group:${group.id}`,
      },
      chevronIcon(),
      el("b", { class: "vault-group-label" }, group.label),
      el("span", { class: "vault-group-n" }, String(rows.length)),
      group.oldest_days != null
        ? el("span", { class: "vault-group-old" }, `oldest change ${group.oldest_days}d`)
        : null,
    );
    head.addEventListener("click", () => {
      // Searching opens every group with a match; a click then folds or opens just this one.
      const set = searching ? state.closedGroups : state.openGroups;
      if (set.has(key)) set.delete(key);
      else set.add(key);
      drawList(parts, state, view);
    });
    const pick = (id: string) => () => {
      state.picker = state.picker === id ? null : id;
      state.saveError = null;
      if (state.picker) state.act?.people();
      drawList(parts, state, view);
    };
    const items = rows.flatMap((row) => {
      const id = `row:${view.vault}/${row.name}`;
      const node = vaultRow(row, { editable, open: state.picker === id, toggle: pick(id) });
      if (!editable || state.picker !== id) return [node];
      return [node, el("li", { class: "vault-detail-row" }, ownerStrip(state, view.vault, [row.name], row.owner ?? null, row))];
    });
    const list = el("ul", { class: "vault-rows", "aria-label": group.label }, ...items);
    list.hidden = !open;
    // "Set owner for all N" covers the whole group, whatever the search or chip shows.
    const everyone = view.secrets.filter((row) => row.group === group.id);
    const groupId = `group:${key}`;
    let setAll: HTMLElement | null = null;
    let strip: HTMLElement | null = null;
    if (editable && open) {
      setAll = el(
        "button",
        {
          type: "button",
          class: "linkish vault-set-all",
          "aria-expanded": String(state.picker === groupId),
          "data-group": group.id,
        },
        `Set owner for all ${everyone.length}${everyone.length > rows.length ? `, ${everyone.length - rows.length} not shown` : ""}`,
      );
      setAll.addEventListener("click", pick(groupId));
      if (state.picker === groupId) {
        const first = everyone[0]?.owner ?? null;
        const same = everyone.every((row) => (row.owner ?? null) === first);
        strip = ownerStrip(state, view.vault, everyone.map((row) => row.name), same ? first : MIXED, null);
      }
    }
    return [
      el(
        "li",
        { class: `vault-group${open ? " is-open" : ""}` },
        el("div", { class: "vault-group-bar" }, head, setAll),
        strip,
        list,
      ),
    ];
  });
  replaceChildren(parts.groups, [
    groups.length
      ? el("ul", { class: "vault-groups" }, ...groups)
      : el("p", { class: "meta vault-empty" }, "No secret matches."),
  ]);
  // A poll or a press draws the controls anew; the search box and the range line are not redrawn.
  if (focused && !focused.key?.startsWith("chip:") && !focused.key?.startsWith("group:")) {
    if (!document.activeElement || document.activeElement === document.body) restoreFocus(parts.list, focused);
  } else restoreFocus(parts.list, focused);
}

function applyOpen(parts: Parts, view: VaultView | null): void {
  const open = remembered.open && view !== null;
  parts.list.hidden = !open;
  parts.toggle.hidden = view === null;
  parts.toggle.setAttribute("aria-expanded", String(open));
  parts.root.classList.toggle("is-open", open);
  const label = parts.toggle.querySelector(".vault-toggle-label");
  if (label && view) label.textContent = open ? "Hide the list" : `Show all ${view.count}`;
}

function draw(parts: Parts, state: State): void {
  const inventory = state.inventory;
  const failure = state.error
    ? state.error instanceof AeRequestError && state.error.status === 403
      ? notice("Only an OmniGent admin can see the Key Vault inventory.", "info")
      : notice(`The Key Vault inventory could not be read (${describeError(state.error)}).`, "error")
    : null;
  const view = inventory ? chosen(inventory) : null;
  const body = parts.root.querySelector<HTMLElement>(".vault-body");
  if (body) body.hidden = view === null;
  const notes: Array<HTMLElement | null> = [failure];
  if (inventory && !view) {
    notes.push(
      notice(
        "No Key Vault reading yet: the box has not reported. Run python -m " +
          "ae_omni_policies.secrets_relay on the box (deploy/README.md, Secret expiry dates).",
        "info",
      ),
    );
  } else if (inventory?.stale) {
    notes.push(
      notice(
        "This reading is over 36 hours old: the box's daily check has not reported. " +
          "Look at systemctl --user status ae-omnigent-secrets-meta.timer on the box.",
        "info",
      ),
    );
  }
  if (!inventory && !state.error) notes.push(el("p", { class: "meta" }, "Reading..."));
  // The alert pass's last failure (2026-10-23); with alerts off the tile already says nothing new.
  if (inventory?.alerts?.on && inventory.alerts.last_error) {
    notes.push(el("p", { class: "meta vault-alerts-error" }, `Expiry alerts: ${inventory.alerts.last_error}`));
  }
  if (view?.read_from) {
    notes.push(
      el(
        "p",
        { class: "meta vault-carried" },
        `${view.vault} could not be read on the last run; showing its list from ${shortDay(view.read_from)}.`,
      ),
    );
  }
  replaceChildren(parts.status, notes);
  if (inventory && view) {
    drawTabs(parts, state, inventory, view);
    drawDue(parts, state, inventory, view);
    drawList(parts, state, view);
  }
  applyOpen(parts, view);
  parts.refreshed.textContent = inventory?.read_at
    ? `Read ${new Date(inventory.read_at).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" })}`
    : "";
  const tile = vaultTile(inventory, state.error);
  setTile(serverOld(inventory ? staleTile(tile, state.error) : tile, !!inventory?.stale && inventory.vaults.length > 0, inventory?.read_at), state.at || undefined);
}

/** The card's body, for activateFabric to put in a band; activateVault fills it. */
export function vaultSection(): HTMLElement {
  const search = el("input", {
    type: "search",
    class: "vault-search-input",
    placeholder: "Search names",
    "aria-label": "Search secret names",
    autocomplete: "off",
    spellcheck: "false",
  });
  const toggle = el(
    "button",
    { type: "button", class: "btn band-btn vault-toggle", "aria-controls": "vault-list" },
    el("span", { class: "vault-toggle-label" }),
    chevronRightIcon(16),
  );
  toggle.hidden = true;
  const list = el(
    "div",
    { class: "vault-list", id: "vault-list" },
    el("div", { class: "va-range", hidden: true }),
    el("label", { class: "vault-search" }, searchIcon(), search),
    el("div", { class: "vault-chips", role: "group", "aria-label": "Filter" }),
    el("div", { class: "vault-groups-wrap" }),
  );
  list.hidden = true;
  return el(
    "div",
    { class: "admin-block admin-vault" },
    el("p", { class: "meta refreshed vault-refreshed" }),
    el("div", { class: "vault-status" }),
    el(
      "div",
      { class: "vault-body" },
      el("div", { class: "va" }),
      el("div", { class: "va-under" }),
      el("div", { class: "vault-bar" }, el("div", { class: "vault-tabs", role: "group", "aria-label": "Vault" }), toggle),
      list,
    ),
  );
}

function partsOf(root: HTMLElement): Parts {
  const find = <T extends HTMLElement>(selector: string): T => {
    const found = root.querySelector<T>(selector);
    if (!found) throw new Error(`Key Vault card is missing ${selector}`);
    return found;
  };
  return {
    root,
    status: find(".vault-status"),
    tabs: find(".vault-tabs"),
    ages: find(".va"),
    due: find(".va-under"),
    range: find(".va-range"),
    words: root.querySelector<HTMLElement>(".band-st"),
    toggle: find<HTMLButtonElement>(".vault-toggle"),
    list: find(".vault-list"),
    search: find<HTMLInputElement>(".vault-search-input"),
    chips: find(".vault-chips"),
    groups: find(".vault-groups-wrap"),
    // The card header carries the time when activateFabric moved it there.
    refreshed:
      root.querySelector<HTMLElement>(".vault-refreshed") ??
      root.closest(".admin-card")?.querySelector<HTMLElement>(".vault-refreshed") ??
      el("p"),
  };
}

let onFocus: (() => void) | null = null;
let generation = 0;
let turn: ReturnType<typeof setTimeout> | null = null;

function stopListening(): void {
  if (turn) clearTimeout(turn);
  turn = null;
  if (!onFocus) return;
  window.removeEventListener("focus", onFocus);
  document.removeEventListener("visibilitychange", onFocus);
  onFocus = null;
}

/** Read and draw the card *root* (from vaultSection, or a card holding it), again on every focus. */
export function activateVault(context: ExtensionContext, root: HTMLElement): void {
  const parts = partsOf(root);
  const mine = ++generation;
  const live = () => generation === mine;
  stopListening();
  const state: State = {
    inventory: null,
    error: null,
    at: 0,
    filter: "all",
    query: "",
    openGroups: new Set(),
    closedGroups: new Set(),
    picker: null,
    saving: false,
    saveError: null,
    people: null,
    peopleState: "unread",
    act: null,
  };
  const redrawList = () => {
    const view = state.inventory ? chosen(state.inventory) : null;
    if (view) drawList(parts, state, view);
  };
  parts.toggle.addEventListener("click", () => {
    remember({ open: !remembered.open });
    const view = state.inventory ? chosen(state.inventory) : null;
    applyOpen(parts, view);
    if (view) drawAges(parts, state, view);
    if (remembered.open) parts.search.focus({ preventScroll: true });
  });
  parts.search.addEventListener("input", () => {
    state.query = parts.search.value;
    state.closedGroups.clear();
    const view = state.inventory ? chosen(state.inventory) : null;
    if (view) drawList(parts, state, view);
  });
  const paintWords = () => {
    const old = notRefreshed(state.at, state.error, STALE_POLL_MS);
    setBandState(parts.words, old ?? vaultWords(state.inventory, state.error));
    parts.root.classList.toggle("is-stale", !!old);
    // Nothing reads on a timer, so the words turn by themselves once a failed read leaves the answer old.
    if (turn) clearTimeout(turn);
    turn =
      state.error && state.at && !old
        ? setTimeout(() => {
            if (live()) paintWords();
          }, state.at + 2 * STALE_POLL_MS + 1000 - Date.now())
        : null;
  };
  let reading: Promise<void> | null = null;
  let drawn = "";
  const refresh = (): Promise<void> => {
    if (reading) return reading;
    reading = fetchVault(context)
      .then(
        (answer) => {
          if (!live()) return;
          state.inventory = answer;
          state.at = Date.now();
          state.error = null;
        },
        (error: unknown) => {
          if (live()) state.error = error ?? new Error("Request failed");
        },
      )
      .then(() => {
        if (!live()) return;
        // An unchanged answer is not redrawn, so an open group or a focused row stays put.
        const next = JSON.stringify([state.inventory, state.error ? describeError(state.error) : null]);
        if (next !== drawn) {
          drawn = next;
          draw(parts, state);
        }
        paintWords();
      })
      .finally(() => {
        reading = null;
      });
    return reading;
  };
  state.act = {
    // The users list is read once per card, the first time a strip opens; a
    // failure leaves the owners already set to choose from.
    people: () => {
      if (state.peopleState !== "unread") return;
      state.peopleState = "reading";
      void fetchVaultPeople(context)
        .then(
          (answer) => {
            if (!live()) return;
            const users = Array.isArray(answer?.users) ? answer.users : [];
            state.people = users
              .map((user) => user?.id)
              .filter((id): id is string => typeof id === "string" && id !== "");
            state.peopleState = "read";
          },
          () => {
            if (live()) state.peopleState = "failed";
          },
        )
        .then(() => {
          if (live() && state.picker) redrawList();
        });
    },
    save: (vault, names, owner) => {
      if (state.saving) return;
      state.saving = true;
      state.saveError = null;
      redrawList();
      void setVaultOwner(context, vault, names, owner).then(
        () => {
          if (!live()) return;
          state.saving = false;
          state.picker = null;
          redrawList();
          // A reading already in flight predates the save, so read again after it.
          void (reading ?? Promise.resolve()).then(() => refresh());
        },
        (error: unknown) => {
          if (!live()) return;
          state.saving = false;
          state.saveError = `Not saved: ${describeError(error)}`;
          redrawList();
        },
      );
    },
  };
  draw(parts, state);
  paintWords();
  void refresh();
  registerRefresh("vault", () => (live() ? refresh() : undefined));
  onFocus = () => {
    if (document.visibilityState === "visible") void refresh();
  };
  window.addEventListener("focus", onFocus);
  document.addEventListener("visibilitychange", onFocus);
}

export function deactivateVault(): void {
  generation++;
  stopListening();
}
