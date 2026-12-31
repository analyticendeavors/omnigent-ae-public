// The Secrets band's tiles (2026-12-23, secrets.ts): one per service the box's keys turn on, problems first.
//
// Why: the owner thinks in services ("does GitHub still work?"), and one service often needs two or three
// keys. The key list behind "Show 24 keys" still names every key.
//
// A service is as bad as its worst key. The rules for red and amber are the ones the chips had: a required
// key that is missing, expired or refused is red; an optional key that is expired or refused, or any key
// near its end date (the server's `expiry_state`), is amber. An optional key that is not set makes no tile.

import type { SecretKey, SecretsStatus } from "./api";

/** Each key's service (ae_omni_policies/secrets_health.py names the keys). */
const NAMES: Readonly<Record<string, string>> = {
  POSTGRES_PASSWORD: "Database",
  AE_CF_ACCESS_CLIENT_ID: "Parking lot",
  AE_CF_ACCESS_CLIENT_SECRET: "Parking lot",
  OMNIGENT_OIDC_CLIENT_SECRET: "Microsoft sign-in",
  OMNIGENT_OIDC_COOKIE_SECRET: "Microsoft sign-in",
  CLAUDE_CODE_OAUTH_TOKEN: "Claude on host",
  AE_GITHUB_TOKEN: "GitHub",
  AE_FABRIC_CAPACITIES_URL: "Fabric capacity",
  AE_FABRIC_CAPACITIES_KEY: "Fabric capacity",
  AE_DATABRICKS_CLIENT_ID: "Databricks",
  AE_DATABRICKS_CLIENT_SECRET: "Databricks",
  AE_AZURE_COST_TENANT_ID: "Azure cost",
  AE_AZURE_COST_CLIENT_ID: "Azure cost",
  AE_AZURE_COST_CLIENT_SECRET: "Azure cost",
  AE_SHARED_ACCOUNTS_KEY: "Shared accounts",
  AE_CARD_SECRETS_KEY: "Saved tokens",
  AE_DECISION_API_KEY: "Preset advisor",
  AE_DECISION_ENDPOINT: "Preset advisor",
  AE_SPEECH_KEY: "Spoken replies",
  AE_GUEST_GIST_TOKEN: "Livestreams",
  AE_GUEST_GIST_ID: "Livestreams",
  AE_COMMUNITY_POST_TOKEN: "Draft posts",
};

/** The one family named after the operator's own capacities: each pair ends in a capacity's name. */
const FAMILIES: ReadonlyArray<readonly [string, string]> = [
  ["AE_FABRIC_WAKE_URL_", "Fabric on and off"],
  ["AE_FABRIC_SUSPEND_KEY_", "Fabric on and off"],
];

/** The service of the key named *key*, or undefined for a key this page does not know. */
export const serviceOfKey = (key: string): string | undefined =>
  Object.hasOwn(NAMES, key) ? NAMES[key] : FAMILIES.find(([start]) => key.startsWith(start))?.[1];

/** Whether *key* shares its service with other keys, so the service's name alone does not name it. */
export const hasSiblings = (key: string): boolean =>
  !Object.hasOwn(NAMES, key) || Object.values(NAMES).filter((name) => name === NAMES[key]).length > 1;

/** The service a key belongs to; a key this page does not know goes by the server's own words for it. */
export const serviceName = (row: SecretKey): string => serviceOfKey(row.key) ?? row.use;

const shortDay = (at: Date): string => at.toLocaleDateString([], { month: "short", day: "numeric" });

/** "today", or "Dec 21"; null for a missing or unreadable time. */
function dayWord(iso: string | null | undefined, now: Date): string | null {
  const at = iso ? new Date(iso) : null;
  if (!at || Number.isNaN(at.getTime())) return null;
  return at.toDateString() === now.toDateString() ? "today" : shortDay(at);
}

/** A key that needs the owner. */
export interface Problem {
  row: SecretKey;
  kind: "missing" | "expired" | "refused" | "soon";
  /** For the accessible name: "refused (401)". */
  text: string;
  tone: "err" | "warn";
}

const KINDS: ReadonlyArray<Problem["kind"]> = ["missing", "expired", "refused", "soon"];

/** Worst first: red before amber, then missing, expired, refused, expiring. */
export const byWorst = (a: Problem, b: Problem): number =>
  a.tone === b.tone ? KINDS.indexOf(a.kind) - KINDS.indexOf(b.kind) : a.tone === "err" ? -1 : 1;

/** Each key that needs the owner, in the server's order. *required*: the server or the host cannot run without it. */
export function problemKeys(status: SecretsStatus): Problem[] {
  const gone = new Set([...status.missing, ...(status.host_missing ?? [])]);
  const out: Problem[] = [];
  const look = (row: SecretKey, required: boolean) => {
    const bad = required ? "err" : "warn";
    if (!row.present || (required && gone.has(row.key))) {
      if (required) out.push({ row, kind: "missing", text: "missing", tone: "err" });
    } else if (row.expiry_state === "expired") out.push({ row, kind: "expired", text: "expired", tone: bad });
    else if (row.check === "failed") {
      out.push({ row, kind: "refused", text: `refused (${row.check_detail ?? "error"})`, tone: bad });
    } else if (row.expiry_state === "soon") {
      out.push({ row, kind: "soon", text: `expires in ${row.days_left ?? 0}d`, tone: "warn" });
    }
  };
  for (const row of status.required) look(row, true);
  // A key the server names as missing without a row of its own still gets one.
  const named = new Set([...status.required, ...status.optional].map((row) => row.key));
  for (const key of gone) if (!named.has(key)) look({ key, use: key, present: false }, true);
  for (const row of status.optional) look(row, false);
  return out;
}

export interface Service {
  name: string;
  /** Red, amber, seen working, or stored with no test. */
  tone: "err" | "warn" | "ok" | "none";
  /** "Works, checked today", "Refused today". */
  words: string;
  /** The key behind a red or amber tile. */
  problem: Problem | null;
  /** Every key of the service this server knows of, set or not, in the server's order. */
  rows: SecretKey[];
}

function problemWords({ kind, row }: Problem, now: Date): string {
  if (kind === "missing") return "Missing";
  if (kind === "expired") return "Expired";
  if (kind === "refused") {
    const day = dayWord(row.checked_at, now);
    return day ? `Refused ${day}` : "Refused";
  }
  const days = row.days_left ?? 0;
  return days < 1 ? "Expires today" : `Expires in ${days} ${days === 1 ? "day" : "days"}`;
}

const ORDER: ReadonlyArray<Service["tone"]> = ["err", "warn", "ok", "none"];

/** The services with a key on the box, problems first, then the ones seen working. */
export function servicesOf(status: SecretsStatus, now: Date = new Date()): Service[] {
  const problems = new Map<string, Problem>();
  for (const problem of problemKeys(status).sort(byWorst)) {
    const name = serviceName(problem.row);
    if (!problems.has(name)) problems.set(name, problem);
  }
  const keys = new Map<string, SecretKey[]>([...problems.keys()].map((name) => [name, []]));
  for (const row of [...status.required, ...status.optional]) {
    const name = serviceName(row);
    if (row.present) keys.set(name, [...(keys.get(name) ?? []), row]);
  }
  const every = [...status.required, ...status.optional];
  const services = [...keys].map(([name, rows]): Omit<Service, "rows"> => {
    const problem = problems.get(name) ?? null;
    if (problem) return { name, tone: problem.tone, words: problemWords(problem, now), problem };
    // "Works" is said only for what was seen working: each present key, today.
    const worked = rows.flatMap((row) => (row.check === "ok" ? [dayWord(row.checked_at, now)] : []));
    const today = worked.filter((day) => day === "today").length;
    const all = worked.length === rows.length;
    if (today === rows.length) return { name, tone: "ok", words: "Works, checked today", problem };
    if (today) return { name, tone: "none", words: `${today} of ${rows.length} checked today`, problem };
    if (!worked.length) return { name, tone: "none", words: "Stored, not tested", problem };
    if (!all) return { name, tone: "none", words: `${worked.length} of ${rows.length} checked`, problem };
    const oldest = rows.map((row) => row.checked_at ?? "").sort()[0];
    const day = dayWord(oldest, now);
    return { name, tone: "ok", words: day ? `Worked ${day}` : "Worked", problem };
  });
  return services
    .map((service): Service => {
      const own = every.filter((row) => serviceName(row) === service.name);
      // A missing key without a row of its own is known by its problem alone.
      return { ...service, rows: own.length || !service.problem ? own : [service.problem.row] };
    })
    .sort((a, b) => ORDER.indexOf(a.tone) - ORDER.indexOf(b.tone));
}
