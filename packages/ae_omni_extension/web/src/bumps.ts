// What a Dependabot pull request raises, read from its own title, and which alerts its merge closes (2026-12-23).

import type { GitAlert, GitPull, PrCard } from "./api";

export interface Bump {
  name: string;
  from: string;
  to: string;
  /** The folder its title names; "" for the repo's top. */
  folder: string;
}

/** What Dependabot's own title says it raises; null for anyone else's pull request and for a grouped one. */
export function bumpOf(pr: GitPull | null): Bump | null {
  if (!pr || pr.cross_repo === true || !/^dependabot(\[bot\])?$/i.test(pr.author ?? "")) return null;
  const found = /\bbump (\S+) from (\S+) to (\S+)(?: in \/?(\S+))?$/i.exec(pr.title.trim());
  return found ? { name: found[1]!, from: found[2]!, to: found[3]!, folder: found[4] ?? "" } : null;
}

const numbers = (version: string): number[] | null => (/^v?\d+(\.\d+)*$/.test(version) ? version.replace(/^v/, "").split(".").map(Number) : null);

/** Whether *version* is *floor* or newer; false when either is not made of plain numbers and they differ. */
function reaches(version: string, floor: string): boolean {
  if (version === floor) return true;
  const [a, b] = [numbers(version), numbers(floor)];
  if (!a || !b) return false;
  for (let i = 0; i < Math.max(a.length, b.length); i++) if ((a[i] ?? 0) !== (b[i] ?? 0)) return (a[i] ?? 0) > (b[i] ?? 0);
  return true;
}

/** Whether *pr*'s title raises *alert*'s package, in the alert's folder, to a version that holds the fix. */
export function raises(pr: GitPull, alert: GitAlert): boolean {
  const bump = bumpOf(pr);
  const folder = alert.manifest.slice(0, Math.max(0, alert.manifest.lastIndexOf("/"))).replace(/^\//, "");
  return Boolean(bump && alert.patched && bump.name.toLowerCase() === alert.package.toLowerCase() && bump.folder === folder && reaches(bump.to, alert.patched));
}

/** Dependabot's branch name for each ecosystem, as the server has it (git_center.py, `_BRANCH_ECOSYSTEM`). */
const BRANCH_ECOSYSTEM: Record<string, string> = {
  PIP: "pip",
  NPM: "npm_and_yarn",
  MAVEN: "maven",
  NUGET: "nuget",
  RUBYGEMS: "bundler",
  GO: "go_modules",
  RUST: "cargo",
  ERLANG: "hex",
  ACTIONS: "github_actions",
};

/**
 * Whether merging *pr* closes *alert*: its title raises the package far enough, its branch is Dependabot's for the
 * alert's ecosystem, in this repository, and it merges into *base*, the default branch. The list does not send the
 * branches, so without the pull request's own answer (*card*) nothing is claimed.
 */
export function closes(pr: GitPull, alert: GitAlert, card: Pick<PrCard, "head_ref" | "base_ref"> | null, base: string): boolean {
  const kind = BRANCH_ECOSYSTEM[alert.ecosystem.toUpperCase()];
  return Boolean(card && kind && pr.cross_repo === false && card.base_ref === base && card.head_ref?.startsWith(`dependabot/${kind}/`) && raises(pr, alert));
}

/** "by one small version", from the two numbers alone. */
export function step({ from, to }: Bump): string {
  const [a, b] = [numbers(from), numbers(to)];
  if (!a || !b) return `from ${from} to ${to}`;
  if (a[0] !== b[0]) return "by a major version";
  if ((a[1] ?? 0) !== (b[1] ?? 0)) return "by a minor version";
  return (b[2] ?? 0) - (a[2] ?? 0) === 1 ? "by one small version" : "by a few small versions";
}
