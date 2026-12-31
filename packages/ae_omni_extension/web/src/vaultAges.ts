// The Key Vault band's four bars (2026-12-23, the owner's vote): how long ago each secret of the chosen vault was
// last changed, and the line under them for a secret that ran out or soon will.
//
// Why: the four counters ("no expiry set 149") answered nothing one could act on, and the list "Needs you" said
// other things than the panel of that name above it. The age is what tells which secrets to renew, so it is the
// picture, and a press opens the full list with just those secrets (vault.ts).
//
// The oldest bar is the server's own "untouched" (180 days, vault_inventory.py), the same field the 180d+ filter
// uses, so the two never disagree. A secret without a change date is in no bar; it is counted under them.

import type { VaultSecret, VaultView } from "./api";
import { el } from "./dom";
import { chevronRightIcon } from "./icons";

export type AgeId = "age-30" | "age-91" | "age-179" | "old";

export const AGES: ReadonlyArray<{ id: AgeId; label: string; days: string }> = [
  { id: "age-30", label: "Last 30 days", days: "in the last 30 days" },
  { id: "age-91", label: "1 to 3 months", days: "31 to 91 days ago" },
  { id: "age-179", label: "3 to 6 months", days: "92 to 179 days ago" },
  { id: "old", label: "6 months or more", days: "180 days ago or more" },
];

/** The bar a secret belongs to; null without a change date. */
export function ageOf(row: Pick<VaultSecret, "untouched" | "updated_days">): AgeId | null {
  if (row.untouched) return "old";
  if (row.updated_days == null) return null;
  return row.updated_days <= 30 ? "age-30" : row.updated_days <= 91 ? "age-91" : "age-179";
}

/** The bars, and the count without a date. A bar with nothing in it is no button. *on* is the range the list shows. */
export function ageBars(view: VaultView, on: string | null, open: (id: AgeId) => void): HTMLElement[] {
  const counts = new Map<AgeId | null, number>();
  for (const row of view.secrets) counts.set(ageOf(row), (counts.get(ageOf(row)) ?? 0) + 1);
  const most = Math.max(1, ...AGES.map(({ id }) => counts.get(id) ?? 0));
  const bars = AGES.map(({ id, label, days }) => {
    const n = counts.get(id) ?? 0;
    const name = `${n} ${n === 1 ? "secret" : "secrets"} last changed ${days}`;
    const fill = el("i");
    fill.style.width = `${n ? Math.max(2, (n / most) * 100) : 0}%`;
    const inside = [
      el("span", { class: "va-label" }, label),
      el("span", { class: "va-bar", "aria-hidden": "true" }, fill),
      el("b", {}, String(n)),
    ];
    if (!n) return el("li", {}, el("div", { class: "va-row", "data-age": id, title: name }, ...inside));
    const bar = el(
      "button",
      {
        type: "button",
        class: "va-row",
        "data-age": id,
        "data-focus-key": id,
        "aria-label": `${name}. Show ${n === 1 ? "it" : "them"}`,
        "aria-pressed": String(on === id),
        title: name,
      },
      ...inside,
      chevronRightIcon(16),
    );
    bar.addEventListener("click", () => open(id));
    return el("li", {}, bar);
  });
  const undated = counts.get(null) ?? 0;
  return [
    el("ul", { class: "va-rows", "aria-label": "Secrets by last change" }, ...bars),
    ...(undated ? [el("p", { class: "meta va-undated" }, `${undated} ${undated === 1 ? "has" : "have"} no date.`)] : []),
  ];
}

/** Whole calendar days from *now* to a date, negative once it is past. */
function daysTo(iso: string, now: number): number {
  const [then, today] = [new Date(iso), new Date(now)];
  return Math.round((then.setHours(0, 0, 0, 0) - today.setHours(0, 0, 0, 0)) / 86_400_000);
}

export interface Due {
  /** The one that comes first, in the tone of its state. */
  first: string;
  tone: "err" | "warn";
  rest: string;
  row: VaultSecret;
  /** The vault of *row*. */
  vault: string;
}

/**
 * The line for the secrets the server calls expired or soon, in every vault: "example-secret ran out yesterday,
 * 2 more within 60 days." A secret of a vault other than *shown* carries that vault's name.
 */
export function dueLine(vaults: VaultView[], shown: string, now = Date.now()): Due | null {
  const copies = vaults
    .flatMap((view) => view.secrets.map((row) => ({ row, vault: view.vault })))
    .filter(({ row }) => row.expiry_state === "expired" || row.expiry_state === "soon")
    .sort((a, b) => Date.parse(a.row.expires ?? "") - Date.parse(b.row.expires ?? "") || a.row.name.localeCompare(b.row.name));
  // One secret a name: a copy that ran out speaks for it, else the one that comes first.
  const due = [...new Set(copies.map(({ row }) => row.name))].map((name) => {
    const own = copies.filter(({ row }) => row.name === name);
    const speaks = own.find(({ row }) => row.expiry_state === "expired") ?? own[0]!;
    return { ...speaks, both: new Set(own.map(({ vault }) => vault)).size > 1 };
  });
  const gone = due.filter(({ row }) => row.expiry_state === "expired");
  const first = gone[0] ?? due[0];
  if (!first) return null;
  const days = first.row.expires ? daysTo(first.row.expires, now) : null;
  const known = days !== null && !Number.isNaN(days);
  const span = known ? `${Math.abs(days)} ${Math.abs(days) === 1 ? "day" : "days"}` : "";
  const when = gone.length
    ? !known ? "ran out" : days >= 0 ? "ran out today" : days === -1 ? "ran out yesterday" : `ran out ${span} ago`
    : !known ? "runs out within 60 days" : days <= 0 ? "runs out today" : days === 1 ? "runs out tomorrow" : `runs out in ${span}`;
  const more = [
    gone.length > 1 ? `${gone.length - 1} more ran out` : "",
    due.length - Math.max(gone.length, 1) > 0 ? `${due.length - Math.max(gone.length, 1)} more within 60 days` : "",
  ].filter(Boolean);
  return {
    first: `${first.row.name}${first.both ? " in both vaults" : first.vault === shown ? "" : ` in ${first.vault}`} ${when}`,
    tone: gone.length ? "err" : "warn",
    rest: `${more.map((words) => `, ${words}`).join("")}.`,
    row: first.row,
    vault: first.vault,
  };
}
