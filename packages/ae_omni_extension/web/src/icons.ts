// Lucide (decided 2026-09-23, icon set (a)): status, quadrant and
// capacity icons rendered from the vanilla `lucide` package inside the
// sandboxed frame. No emoji anywhere in the page. Tabler icons are inlined
// at the end: the merge method's tick (2026-09-25), the Open on GitHub
// button's external link (2026-09-27), the pull request cards' state and
// chip icons and a session row's "..." menu button (2026-10-14). Fabric
// Admin's action icons are lucide: power, clock and the links menu's external
// link (2026-10-16, second pass; its state is a coloured dot since then, so
// the state icons of the first pass went). The Databricks section's Start,
// Stop and Refresh are Tabler, inlined (2026-10-19), and so is the Deploys
// section's pause on Hold (2026-10-19).

import {
  Archive,
  CalendarClock,
  ChevronDown,
  CircleDashed,
  CircleDot,
  CircleX,
  CircleCheck,
  CircleParking,
  CirclePause,
  CirclePlay,
  Clipboard,
  ClipboardList,
  Clock,
  createElement,
  Flame,
  FolderGit2,
  Funnel,
  UserPlus,
  Users,
  LayoutDashboard,
  MessageCircleQuestion,
  Play,
  Plus,
  Power,
  Search,
  Send,
  SlidersHorizontal,
  Sparkles,
  Split,
  type IconNode,
} from "lucide";
import type { AeStatus, CiState, WaitKind } from "./api";

const STATUS_ICONS: Record<AeStatus, [IconNode, string]> = {
  working: [CirclePlay, "working"],
  blocked: [CirclePause, "blocked"],
  review: [CircleCheck, "review"],
  parked: [CircleParking, "parked"],
  reference: [Archive, "reference"],
};

const QUADRANT_ICONS: Record<string, [IconNode, string]> = {
  hotfix: [Flame, "hotfix"],
  feature: [Sparkles, "feature"],
  admin: [ClipboardList, "admin"],
};

function render(node: IconNode, label: string, extraClass: string): SVGElement {
  const svg = createElement(node, {
    class: `icon ${extraClass}`,
    width: 18,
    height: 18,
    "aria-label": label,
    role: "img",
  });
  svg.appendChild(
    Object.assign(document.createElementNS("http://www.w3.org/2000/svg", "title"), {
      textContent: label,
    }),
  );
  return svg;
}

export function statusIcon(status: AeStatus): SVGElement {
  const [node, label] = STATUS_ICONS[status];
  return render(node, label, `icon-${status}`);
}

/** The parked icon as a lot row's marker, named for its sessions (2026-10-14). */
export function parkedIcon(label: string): SVGElement {
  return render(CircleParking, label, "icon-parked parked-mark");
}

/** The quadrant's icon, or null for a value the vocabulary does not know. */
export function quadrantIcon(quadrant: string | null): SVGElement | null {
  if (!quadrant) return null;
  const entry = QUADRANT_ICONS[quadrant];
  return entry ? render(entry[0], entry[1], `icon-${quadrant}`) : null;
}

/** How a Fabric capacity's state reads (fabric.ts sorts each state into one). */
export type FabricTone = "on" | "off" | "busy" | "failed" | "unknown";

/**
 * The Admin Center's Fabric section buttons (2026-10-16, second pass): each
 * button carries its own name.
 */
export function powerIcon(): SVGElement {
  return decorative(Power, "icon-power", 16);
}

export function userPlusIcon(): SVGElement {
  return decorative(UserPlus, "icon-user-plus", 16);
}

export function clockIcon(): SVGElement {
  return decorative(Clock, "icon-clock", 16);
}

/** The Shorts tracker's Paste result (2026-12-10, shorts/view.ts). */
export function clipboardIcon(): SVGElement {
  return decorative(Clipboard, "icon-clipboard", 16);
}

/** A digest or a report in Needs you (needsCards.ts, 2026-12-22). */
export function digestIcon(): SVGElement {
  return decorative(ClipboardList, "icon-digest", 16);
}

/** Decorative: the text next to it carries the meaning. */
export function decorative(node: IconNode, extraClass: string, size = 18): SVGElement {
  return createElement(node, {
    class: `icon ${extraClass}`,
    width: size,
    height: size,
    "aria-hidden": "true",
  });
}

export function chevronIcon(): SVGElement {
  return decorative(ChevronDown, "icon-chevron");
}

export function playIcon(): SVGElement {
  return decorative(Play, "icon-play", 16);
}

// Your move (2026-09-24): why a session waits on the owner, and a pull request's CI.
const WAIT_ICONS: Record<WaitKind, [IconNode, string]> = {
  gate: [Split, "open gate"],
  awaiting: [MessageCircleQuestion, "waiting on an answer"],
  blocked: [CirclePause, "blocked"],
  review: [CircleCheck, "review"],
};

const CI_ICONS: Record<CiState, [IconNode, string]> = {
  passing: [CircleCheck, "CI passing"],
  failing: [CircleX, "CI failing"],
  pending: [CircleDashed, "CI running"],
  none: [CircleDashed, "no CI"],
  unknown: [CircleDashed, "CI state unknown"],
};

export function waitIcon(kind: WaitKind): SVGElement {
  const [node, label] = WAIT_ICONS[kind];
  return render(node, label, `icon-wait-${kind}`);
}

export function ciIcon(state: CiState): SVGElement {
  const [node, label] = CI_ICONS[state];
  return render(node, label, `icon-ci-${state}`);
}

export function dueIcon(): SVGElement {
  return decorative(CalendarClock, "icon-due");
}

export function yourMoveIcon(): SVGElement {
  return decorative(LayoutDashboard, "icon-your-move");
}

/** A session with no `ae.status` yet (Unsorted, 2026-09-24). */
export function unsortedIcon(): SVGElement {
  return render(CircleDashed, "no status", "icon-unsorted");
}

// The lot's search, filters and repository line (2026-09-25, issue 28).
export function searchIcon(): SVGElement {
  return decorative(Search, "icon-search", 16);
}

export function filterIcon(): SVGElement {
  return decorative(Funnel, "icon-filter", 16);
}

export function repoIcon(): SVGElement {
  return decorative(FolderGit2, "icon-repo", 13);
}

// Tabler's `check` outline icon (tabler.io/icons/icon/check), inlined as its one
// path: it ticks the chosen merge method exactly as the chat's PR card does
// (AePrCards.tsx draws the same path). 2026-09-25.
const TABLER_CHECK: IconNode = [["path", { d: "M5 12l5 5l10 -10" }]];

export function checkIcon(): SVGElement {
  return decorative(TABLER_CHECK, "pr-check", 14);
}

// Tabler's `external-link` outline icon (tabler.io/icons/icon/external-link,
// @tabler/icons 3.46.0), inlined as its three paths for the Open on GitHub
// button (openLink.ts, 2026-09-27).
const TABLER_EXTERNAL_LINK: IconNode = [
  ["path", { d: "M12 6h-6a2 2 0 0 0 -2 2v10a2 2 0 0 0 2 2h10a2 2 0 0 0 2 -2v-6" }],
  ["path", { d: "M11 13l9 -9" }],
  ["path", { d: "M15 4h5v5" }],
];

export function externalLinkIcon(): SVGElement {
  return decorative(TABLER_EXTERNAL_LINK, "icon-external", 16);
}

// Tabler's `copy` outline icon, @tabler/icons 3.46.0: the Copy link button is
// icon-only since 2026-10-14, so a phone card keeps its buttons on one row.
const TABLER_COPY: IconNode = [
  [
    "path",
    {
      d: "M7 9.667a2.667 2.667 0 0 1 2.667 -2.667h8.666a2.667 2.667 0 0 1 2.667 2.667v8.666a2.667 2.667 0 0 1 -2.667 2.667h-8.666a2.667 2.667 0 0 1 -2.667 -2.667l0 -8.666",
    },
  ],
  [
    "path",
    {
      d: "M4.012 16.737a2.005 2.005 0 0 1 -1.012 -1.737v-10c0 -1.1 .9 -2 2 -2h10c.75 0 1.158 .385 1.5 1",
    },
  ],
];

export function copyIcon(): SVGElement {
  return decorative(TABLER_COPY, "icon-copy", 16);
}

// Tabler's `dots` outline icon, @tabler/icons 3.46.0: a session row's "..."
// menu button (cards.ts, 2026-10-14).
const TABLER_DOTS: IconNode = [
  ["path", { d: "M4 12a1 1 0 1 0 2 0a1 1 0 1 0 -2 0" }],
  ["path", { d: "M11 12a1 1 0 1 0 2 0a1 1 0 1 0 -2 0" }],
  ["path", { d: "M18 12a1 1 0 1 0 2 0a1 1 0 1 0 -2 0" }],
];

export function dotsIcon(): SVGElement {
  return decorative(TABLER_DOTS, "icon-dots");
}

// Tabler's `x` outline icon, @tabler/icons 3.46.0: a merged card's Dismiss
// (prs.ts, 2026-10-15).
const TABLER_X: IconNode = [
  ["path", { d: "M18 6l-12 12" }],
  ["path", { d: "M6 6l12 12" }],
];

export function closeIcon(): SVGElement {
  return decorative(TABLER_X, "icon-close", 16);
}

// The pull request cards (2026-10-14, the owner: calmer cards): the head's icon
// names the state in GitHub's colours (open green, draft grey, merged purple,
// closed red), and each chip shows its tone as a shape, so colour is never the
// only signal. Tabler outline icons, @tabler/icons 3.46.0.
const PULL_ENDS: IconNode = [
  ["path", { d: "M4 18a2 2 0 1 0 4 0a2 2 0 1 0 -4 0" }],
  ["path", { d: "M4 6a2 2 0 1 0 4 0a2 2 0 1 0 -4 0" }],
  ["path", { d: "M16 18a2 2 0 1 0 4 0a2 2 0 1 0 -4 0" }],
];

const TABLER_PULL: IconNode = [
  ...PULL_ENDS,
  ["path", { d: "M6 8l0 8" }],
  ["path", { d: "M11 6h5a2 2 0 0 1 2 2v8" }],
  ["path", { d: "M14 9l-3 -3l3 -3" }],
];

const TABLER_PULL_DRAFT: IconNode = [
  ...PULL_ENDS,
  ["path", { d: "M6 8v8" }],
  ["path", { d: "M18 11h.01" }],
  ["path", { d: "M18 6h.01" }],
];

const TABLER_PULL_CLOSED: IconNode = [
  ...PULL_ENDS,
  ["path", { d: "M6 8v8" }],
  ["path", { d: "M18 11v5" }],
  ["path", { d: "M16 4l4 4m0 -4l-4 4" }],
];

const TABLER_MERGE: IconNode = [
  ["path", { d: "M5 18a2 2 0 1 0 4 0a2 2 0 1 0 -4 0" }],
  ["path", { d: "M5 6a2 2 0 1 0 4 0a2 2 0 1 0 -4 0" }],
  ["path", { d: "M15 12a2 2 0 1 0 4 0a2 2 0 1 0 -4 0" }],
  ["path", { d: "M7 8l0 8" }],
  ["path", { d: "M7 8a4 4 0 0 0 4 4h4" }],
];

export type PullState = "open" | "merged" | "closed";

const PULL_ICONS: Record<PullState | "draft", [IconNode, string]> = {
  open: [TABLER_PULL, "open pull request"],
  draft: [TABLER_PULL_DRAFT, "draft pull request"],
  merged: [TABLER_MERGE, "merged pull request"],
  closed: [TABLER_PULL_CLOSED, "closed pull request"],
};

/** A pull request's state icon; Your move's rows are open, so *state* defaults to it. */
export function pullIcon(draft: boolean, state: PullState = "open"): SVGElement {
  const key = state === "open" && draft ? "draft" : state;
  const [node, label] = PULL_ICONS[key];
  return render(node, label, `icon-pull icon-pull-${key}`);
}

const CIRCLE: IconNode = [["path", { d: "M3 12a9 9 0 1 0 18 0a9 9 0 1 0 -18 0" }]];

/** A chip's tone: fine, waiting, worth a look, nothing to say, or blocking. */
export type ChipTone = "ok" | "wait" | "warn" | "muted" | "err";

const TONE_ICONS: Record<ChipTone, IconNode> = {
  ok: [...CIRCLE, ["path", { d: "M9 12l2 2l4 -4" }]],
  wait: [
    ["path", { d: "M3 12a9 9 0 1 0 18 0a9 9 0 0 0 -18 0" }],
    ["path", { d: "M12 7v5l3 3" }],
  ],
  warn: [
    ["path", { d: "M3 12a9 9 0 1 0 18 0a9 9 0 0 0 -18 0" }],
    ["path", { d: "M12 8v4" }],
    ["path", { d: "M12 16h.01" }],
  ],
  muted: [
    ["path", { d: "M8.56 3.69a9 9 0 0 0 -2.92 1.95" }],
    ["path", { d: "M3.69 8.56a9 9 0 0 0 -.69 3.44" }],
    ["path", { d: "M3.69 15.44a9 9 0 0 0 1.95 2.92" }],
    ["path", { d: "M8.56 20.31a9 9 0 0 0 3.44 .69" }],
    ["path", { d: "M15.44 20.31a9 9 0 0 0 2.92 -1.95" }],
    ["path", { d: "M20.31 15.44a9 9 0 0 0 .69 -3.44" }],
    ["path", { d: "M20.31 8.56a9 9 0 0 0 -1.95 -2.92" }],
    ["path", { d: "M15.44 3.69a9 9 0 0 0 -3.44 -.69" }],
  ],
  err: [...CIRCLE, ["path", { d: "M10 10l4 4m0 -4l-4 4" }]],
};

/** Decorative: the chip's text says what the icon shows. */
export function toneIcon(tone: ChipTone): SVGElement {
  return decorative(TONE_ICONS[tone], "pr-tone", 14);
}

// The Admin Center's Databricks section (2026-10-19, databricks.ts): a
// warehouse's Start and Stop, and the spend strip's Refresh. Tabler outline
// icons, @tabler/icons 3.46.0 (player-play, player-stop, refresh).
const TABLER_PLAYER_PLAY: IconNode = [["path", { d: "M7 4v16l13 -8l-13 -8" }]];

const TABLER_REFRESH: IconNode = [
  ["path", { d: "M20 11a8.1 8.1 0 0 0 -15.5 -2m-.5 -4v4h4" }],
  ["path", { d: "M4 13a8.1 8.1 0 0 0 15.5 2m.5 4v-4h-4" }],
];

export function startIcon(): SVGElement {
  return decorative(TABLER_PLAYER_PLAY, "icon-start", 16);
}

export function refreshIcon(): SVGElement {
  return decorative(TABLER_REFRESH, "icon-refresh", 16);
}

// The Admin Center's Deploys section (2026-10-19, deploys.ts): the Hold
// buttons. Tabler outline icon, @tabler/icons 3.46.0 (player-pause); Resume
// reuses player-play (startIcon).
const TABLER_PLAYER_PAUSE: IconNode = [
  ["path", { d: "M6 6a1 1 0 0 1 1 -1h2a1 1 0 0 1 1 1v12a1 1 0 0 1 -1 1h-2a1 1 0 0 1 -1 -1l0 -12" }],
  [
    "path",
    { d: "M14 6a1 1 0 0 1 1 -1h2a1 1 0 0 1 1 1v12a1 1 0 0 1 -1 1h-2a1 1 0 0 1 -1 -1l0 -12" },
  ],
];

export function pauseIcon(): SVGElement {
  return decorative(TABLER_PLAYER_PAUSE, "icon-pause", 16);
}

// The Admin Center's Shared Claude accounts (2026-10-20): the Shared tag on
// each account, and since the section gave way to a count tile the same day
// (tiles.ts), that tile's icon. Since 2026-10-21 also the Accounts card's
// badge (accounts.ts), at 16 px. Tabler outline icon, @tabler/icons 3.46.0
// (users-group), the one the chat's account picker shows beside a shared
// account too.
const TABLER_USERS_GROUP: IconNode = [
  ["path", { d: "M10 13a2 2 0 1 0 4 0a2 2 0 0 0 -4 0" }],
  ["path", { d: "M8 21v-1a2 2 0 0 1 2 -2h4a2 2 0 0 1 2 2v1" }],
  ["path", { d: "M15 5a2 2 0 1 0 4 0a2 2 0 0 0 -4 0" }],
  ["path", { d: "M17 10h2a2 2 0 0 1 2 2v1" }],
  ["path", { d: "M5 5a2 2 0 1 0 4 0a2 2 0 0 0 -4 0" }],
  ["path", { d: "M3 13v-1a2 2 0 0 1 2 -2h2" }],
];

export function sharedIcon(size = 14): SVGElement {
  return decorative(TABLER_USERS_GROUP, "icon-shared", size);
}

// The Admin Center dashboard (2026-10-20, tiles.ts and board.ts): the tile
// labels' and the card headers' icon badges. Tabler outline icons,
// @tabler/icons 3.46.0 (tag, bolt, database, key, server, rocket,
// shield-check, coin, chevron-down). The Shared accounts tile reuses
// users-group above, and the Deploy hold tile player-pause.
const TABLER_TAG: IconNode = [
  ["path", { d: "M6.5 7.5a1 1 0 1 0 2 0a1 1 0 1 0 -2 0" }],
  [
    "path",
    {
      d: "M3 6v5.172a2 2 0 0 0 .586 1.414l7.71 7.71a2.41 2.41 0 0 0 3.408 0l5.592 -5.592a2.41 2.41 0 0 0 0 -3.408l-7.71 -7.71a2 2 0 0 0 -1.414 -.586h-5.172a3 3 0 0 0 -3 3z",
    },
  ],
];
const TABLER_BOLT: IconNode = [["path", { d: "M13 3l0 7l6 0l-8 11l0 -7l-6 0l8 -11" }]];
const TABLER_DATABASE: IconNode = [
  ["path", { d: "M4 6a8 3 0 1 0 16 0a8 3 0 1 0 -16 0" }],
  ["path", { d: "M4 6v6a8 3 0 0 0 16 0v-6" }],
  ["path", { d: "M4 12v6a8 3 0 0 0 16 0v-6" }],
];
const TABLER_KEY: IconNode = [
  [
    "path",
    {
      d: "M16.555 3.843l3.602 3.602a2.877 2.877 0 0 1 0 4.069l-2.643 2.643a2.877 2.877 0 0 1 -4.069 0l-.301 -.301l-6.558 6.558a2 2 0 0 1 -1.239 .578l-.175 .008h-1.172a1 1 0 0 1 -.993 -.883l-.007 -.117v-1.172a2 2 0 0 1 .467 -1.284l.119 -.13l.414 -.414h2v-2h2v-2l2.144 -2.144l-.301 -.301a2.877 2.877 0 0 1 0 -4.069l2.643 -2.643a2.877 2.877 0 0 1 4.069 0z",
    },
  ],
  ["path", { d: "M15 9h.01" }],
];
const TABLER_SERVER: IconNode = [
  ["path", { d: "M3 7a3 3 0 0 1 3 -3h12a3 3 0 0 1 3 3v2a3 3 0 0 1 -3 3h-12a3 3 0 0 1 -3 -3z" }],
  [
    "path",
    { d: "M3 15a3 3 0 0 1 3 -3h12a3 3 0 0 1 3 3v2a3 3 0 0 1 -3 3h-12a3 3 0 0 1 -3 -3l0 -2" },
  ],
  ["path", { d: "M7 8l0 .01" }],
  ["path", { d: "M7 16l0 .01" }],
];
const TABLER_ROCKET: IconNode = [
  [
    "path",
    { d: "M4 13a8 8 0 0 1 7 7a6 6 0 0 0 3 -5a9 9 0 0 0 6 -8a3 3 0 0 0 -3 -3a9 9 0 0 0 -8 6a6 6 0 0 0 -5 3" },
  ],
  ["path", { d: "M7 14a6 6 0 0 0 -3 6a6 6 0 0 0 6 -3" }],
  ["path", { d: "M14 9a1 1 0 1 0 2 0a1 1 0 1 0 -2 0" }],
];
const TABLER_SHIELD_CHECK: IconNode = [
  [
    "path",
    { d: "M11.46 20.846a12 12 0 0 1 -7.96 -14.846a12 12 0 0 0 8.5 -3a12 12 0 0 0 8.5 3a12 12 0 0 1 -.09 7.06" },
  ],
  ["path", { d: "M15 19l2 2l4 -4" }],
];
const TABLER_COIN: IconNode = [
  ["path", { d: "M3 12a9 9 0 1 0 18 0a9 9 0 1 0 -18 0" }],
  [
    "path",
    { d: "M14.8 9a2 2 0 0 0 -1.8 -1h-2a2 2 0 1 0 0 4h2a2 2 0 1 1 0 4h-2a2 2 0 0 1 -1.8 -1" },
  ],
  ["path", { d: "M12 7v10" }],
];
const TABLER_CHEVRON_DOWN: IconNode = [["path", { d: "M6 9l6 6l6 -6" }]];

export function tagIcon(): SVGElement {
  return decorative(TABLER_TAG, "icon-tag", 14);
}

export function boltIcon(size = 14): SVGElement {
  return decorative(TABLER_BOLT, "icon-bolt", size);
}

export function databaseIcon(): SVGElement {
  return decorative(TABLER_DATABASE, "icon-database", 14);
}

export function keyIcon(size = 14): SVGElement {
  return decorative(TABLER_KEY, "icon-key", size);
}

export function serverIcon(size = 14): SVGElement {
  return decorative(TABLER_SERVER, "icon-server", size);
}

export function rocketIcon(): SVGElement {
  return decorative(TABLER_ROCKET, "icon-rocket", 16);
}

export function shieldCheckIcon(): SVGElement {
  return decorative(TABLER_SHIELD_CHECK, "icon-shield", 16);
}

// The Home security band (2026-12-23, homeSecurity.ts): the internet, the firewall and the house.
const GUARD: IconNode = [
  ["path", { d: "M12 3 5 6v5c0 4.6 3 8.3 7 10 4-1.7 7-5.4 7-10V6z" }],
  ["path", { d: "m9 12 2 2 4-4" }],
];
const GLOBE: IconNode = [
  ["circle", { cx: "12", cy: "12", r: "9" }],
  ["path", { d: "M3 12h18M12 3c3 3 3 15 0 18M12 3c-3 3-3 15 0 18" }],
];
const HOUSE: IconNode = [["path", { d: "m4 11 8-7 8 7v8a1 1 0 0 1-1 1h-4v-6H9v6H5a1 1 0 0 1-1-1z" }]];

export function guardIcon(size = 16): SVGElement {
  return decorative(GUARD, "icon-guard", size);
}

export function globeIcon(size = 30): SVGElement {
  return decorative(GLOBE, "icon-globe", size);
}

export function houseIcon(size = 30): SVGElement {
  return decorative(HOUSE, "icon-house", size);
}

const TABLER_SHIELD_ALERT: IconNode = [
  ["path", { d: "M12 3a12 12 0 0 0 8.5 3a12 12 0 0 1 -8.5 15a12 12 0 0 1 -8.5 -15a12 12 0 0 0 8.5 -3" }],
  ["path", { d: "M12 8v4M12 16h.01" }],
];

/** A security alert (a Dependabot row's square, 2026-12-22). */
export function shieldAlertIcon(): SVGElement {
  return decorative(TABLER_SHIELD_ALERT, "icon-shield-alert", 18);
}

const TABLER_CLOUD: IconNode = [
  [
    "path",
    {
      d: "M6.657 18c-2.572 0 -4.657 -2.007 -4.657 -4.483c0 -2.475 2.085 -4.482 4.657 -4.482c.393 -1.762 1.794 -3.2 3.675 -3.773c1.88 -.572 3.956 -.193 5.444 1c1.488 1.19 2.162 3.007 1.77 4.769h.99c1.913 0 3.464 1.56 3.464 3.486c0 1.927 -1.551 3.487 -3.465 3.487h-11.878",
    },
  ],
];

export function cloudIcon(): SVGElement {
  return decorative(TABLER_CLOUD, "icon-cloud", 16);
}

const TABLER_GRIP: IconNode = [
  ["path", { d: "M8 5a1 1 0 1 0 2 0a1 1 0 1 0 -2 0" }],
  ["path", { d: "M8 12a1 1 0 1 0 2 0a1 1 0 1 0 -2 0" }],
  ["path", { d: "M8 19a1 1 0 1 0 2 0a1 1 0 1 0 -2 0" }],
  ["path", { d: "M14 5a1 1 0 1 0 2 0a1 1 0 1 0 -2 0" }],
  ["path", { d: "M14 12a1 1 0 1 0 2 0a1 1 0 1 0 -2 0" }],
  ["path", { d: "M14 19a1 1 0 1 0 2 0a1 1 0 1 0 -2 0" }],
];

/** The handle a card is dragged by (board.ts). */
export function gripIcon(): SVGElement {
  return decorative(TABLER_GRIP, "icon-grip", 16);
}

export function coinIcon(): SVGElement {
  return decorative(TABLER_COIN, "icon-coin", 16);
}

export function foldIcon(): SVGElement {
  return decorative(TABLER_CHEVRON_DOWN, "icon-fold", 16);
}

// The Key Vault card (2026-10-23, vault.ts): Tabler lock for its badge and tile,
// pencil for a row's Edit link.
const TABLER_LOCK: IconNode = [
  [
    "path",
    { d: "M5 13a2 2 0 0 1 2 -2h10a2 2 0 0 1 2 2v6a2 2 0 0 1 -2 2h-10a2 2 0 0 1 -2 -2v-6z" },
  ],
  ["path", { d: "M11 16a1 1 0 1 0 2 0a1 1 0 1 0 -2 0" }],
  ["path", { d: "M8 11v-4a4 4 0 1 1 8 0v4" }],
];
const TABLER_PENCIL: IconNode = [
  ["path", { d: "M4 20h4l10.5 -10.5a2.828 2.828 0 1 0 -4 -4l-10.5 10.5v4" }],
  ["path", { d: "M13.5 6.5l4 4" }],
];

export function lockIcon(size = 14): SVGElement {
  return decorative(TABLER_LOCK, "icon-lock", size);
}

// The Shorts tracker (2026-12-17): a full video's wide frame and a Short's tall one, so the two read apart.
const WIDE_VIDEO: IconNode = [
  ["rect", { x: "2", y: "5", width: "20", height: "14", rx: "3" }],
  ["path", { d: "M10 9.2v5.6l5 -2.8z", fill: "currentColor" }],
];
const TALL_VIDEO: IconNode = [
  ["rect", { x: "6.5", y: "2", width: "11", height: "20", rx: "3" }],
  ["path", { d: "M10.5 9.4v5.2l4.2 -2.6z", fill: "currentColor" }],
];

export function wideVideoIcon(size = 15): SVGElement {
  return decorative(WIDE_VIDEO, "icon-video-wide", size);
}

export function tallVideoIcon(size = 15): SVGElement {
  return decorative(TALL_VIDEO, "icon-video-tall", size);
}

/** The box writes it: a four-pointed star. */
export function sparkIcon(size = 16): SVGElement {
  return decorative([["path", { d: "M12 3l2 6l6 2l-6 2l-2 6l-2 -6l-6 -2l6 -2z" }]], "icon-spark", size);
}

export function pencilIcon(size = 14): SVGElement {
  return decorative(TABLER_PENCIL, "icon-pencil", size);
}

// The Decision model card (2026-11-07, decision.ts): Tabler scale for its badge and tile.
const TABLER_SCALE: IconNode = [
  ["path", { d: "M7 20l10 0" }],
  ["path", { d: "M6 6l6 -1l6 1" }],
  ["path", { d: "M12 3l0 17" }],
  ["path", { d: "M9 12l-3 -6l-3 6a3 3 0 0 0 6 0" }],
  ["path", { d: "M21 12l-3 -6l-3 6a3 3 0 0 0 6 0" }],
];

export function scaleIcon(size = 14): SVGElement {
  return decorative(TABLER_SCALE, "icon-scale", size);
}

// The Git repos card (2026-10-24, git.ts): Tabler git-branch for its badge and tile.
const TABLER_GIT_BRANCH: IconNode = [
  ["path", { d: "M7 18m-2 0a2 2 0 1 0 4 0a2 2 0 1 0 -4 0" }],
  ["path", { d: "M7 6m-2 0a2 2 0 1 0 4 0a2 2 0 1 0 -4 0" }],
  ["path", { d: "M17 6m-2 0a2 2 0 1 0 4 0a2 2 0 1 0 -4 0" }],
  ["path", { d: "M7 8l0 8" }],
  ["path", { d: "M9 18h6a2 2 0 0 0 2 -2v-5" }],
  ["path", { d: "M14 14l3 -3l3 3" }],
];

export function gitBranchIcon(size = 14): SVGElement {
  return decorative(TABLER_GIT_BRANCH, "icon-git-branch", size);
}

// The Presets card (2026-10-24, presets.ts): Tabler chart-bar for its badge.
const TABLER_CHART_BAR: IconNode = [
  ["path", { d: "M3 12m0 1a1 1 0 0 1 1 -1h4a1 1 0 0 1 1 1v6a1 1 0 0 1 -1 1h-4a1 1 0 0 1 -1 -1z" }],
  ["path", { d: "M9 8m0 1a1 1 0 0 1 1 -1h4a1 1 0 0 1 1 1v10a1 1 0 0 1 -1 1h-4a1 1 0 0 1 -1 -1z" }],
  ["path", { d: "M15 4m0 1a1 1 0 0 1 1 -1h4a1 1 0 0 1 1 1v14a1 1 0 0 1 -1 1h-4a1 1 0 0 1 -1 -1z" }],
  ["path", { d: "M4 20l14 0" }],
];

export function chartBarIcon(size = 14): SVGElement {
  return decorative(TABLER_CHART_BAR, "icon-chart-bar", size);
}

// The Box health tile and its monitor (2026-10-28, boxHealth.ts): Tabler gauge.
const TABLER_GAUGE: IconNode = [
  ["path", { d: "M3 12a9 9 0 1 0 18 0a9 9 0 0 0 -18 0" }],
  ["path", { d: "M11 12a1 1 0 1 0 2 0a1 1 0 1 0 -2 0" }],
  ["path", { d: "M13.41 10.59l2.59 -2.59" }],
  ["path", { d: "M7 12a5 5 0 0 1 5 -5" }],
];

export function gaugeIcon(size = 14): SVGElement {
  return decorative(TABLER_GAUGE, "icon-gauge", size);
}

// The small info button on a setting's hint (2026-10-28, hint.ts): Tabler info-circle.
const TABLER_INFO: IconNode = [
  ["path", { d: "M3 12a9 9 0 1 0 18 0a9 9 0 0 0 -18 0" }],
  ["path", { d: "M12 9h.01" }],
  ["path", { d: "M11 12h1v4h1" }],
];

export function infoIcon(size = 14): SVGElement {
  return decorative(TABLER_INFO, "icon-info", size);
}

// Tabler's `alert-triangle`, `circle-check` and `clock` outline icons,
// @tabler/icons 3.46.0: the Box health card's worst-state pill and the queued
// cleanup request's row (boxHealth.ts, 2026-10-29).
const TABLER_ALERT_TRIANGLE: IconNode = [
  ["path", { d: "M12 9v4" }],
  [
    "path",
    {
      d: "M10.363 3.591l-8.106 13.534a1.914 1.914 0 0 0 1.636 2.871h16.214a1.914 1.914 0 0 0 1.636 -2.87l-8.106 -13.536a1.914 1.914 0 0 0 -3.274 0z",
    },
  ],
  ["path", { d: "M12 16h.01" }],
];
const TABLER_CIRCLE_CHECK: IconNode = [
  ["path", { d: "M12 12m-9 0a9 9 0 1 0 18 0a9 9 0 1 0 -18 0" }],
  ["path", { d: "M9 12l2 2l4 -4" }],
];
const TABLER_CLOCK: IconNode = [
  ["path", { d: "M3 12a9 9 0 1 0 18 0a9 9 0 0 0 -18 0" }],
  ["path", { d: "M12 7v5l3 3" }],
];

export function alertTriangleIcon(): SVGElement {
  return decorative(TABLER_ALERT_TRIANGLE, "icon-alert", 15);
}

export function circleCheckIcon(size = 15): SVGElement {
  return decorative(TABLER_CIRCLE_CHECK, "icon-circle-check", size);
}

export function queuedClockIcon(): SVGElement {
  return decorative(TABLER_CLOCK, "icon-queued", 16);
}

// Tabler's `circle-dashed` outline icon, @tabler/icons 3.46.0: the worst-state pill
// when there is no reading (boxHealth.ts, 2026-10-29).
const TABLER_CIRCLE_DASHED: IconNode = [
  ["path", { d: "M8.56 3.69a9 9 0 0 0 -2.92 1.95" }],
  ["path", { d: "M3.69 8.56a9 9 0 0 0 -.69 3.44" }],
  ["path", { d: "M3.69 15.44a9 9 0 0 0 1.95 2.92" }],
  ["path", { d: "M8.56 20.31a9 9 0 0 0 3.44 .69" }],
  ["path", { d: "M15.44 20.31a9 9 0 0 0 2.92 -1.95" }],
  ["path", { d: "M20.31 15.44a9 9 0 0 0 .69 -3.44" }],
  ["path", { d: "M20.31 8.56a9 9 0 0 0 -1.95 -2.92" }],
  ["path", { d: "M15.44 3.69a9 9 0 0 0 -3.44 -.69" }],
];

export function circleDashedIcon(): SVGElement {
  return decorative(TABLER_CIRCLE_DASHED, "icon-circle-dashed", 15);
}

// Tabler's `message` and `eye-off` outline icons, @tabler/icons 3.46.0: a Needs you
// row's Review and Dismiss buttons (attention.ts, 2026-11-03).
const TABLER_MESSAGE: IconNode = [
  ["path", { d: "M8 9h8" }],
  ["path", { d: "M8 13h6" }],
  [
    "path",
    {
      d: "M18 4a3 3 0 0 1 3 3v8a3 3 0 0 1 -3 3h-5l-5 3v-3h-3a3 3 0 0 1 -3 -3v-8a3 3 0 0 1 3 -3h12z",
    },
  ],
];
const TABLER_EYE_OFF: IconNode = [
  ["path", { d: "M10.585 10.587a2 2 0 0 0 2.829 2.828" }],
  [
    "path",
    {
      d: "M16.681 16.673a8.717 8.717 0 0 1 -4.681 1.327c-3.6 0 -6.6 -2 -9 -6c1.272 -2.12 2.712 -3.678 4.32 -4.674m2.86 -1.146a9.055 9.055 0 0 1 1.82 -.18c3.6 0 6.6 2 9 6c-.666 1.11 -1.379 2.067 -2.138 2.87",
    },
  ],
  ["path", { d: "M3 3l18 18" }],
];

// Tabler's `list-check` outline icon, @tabler/icons 3.46.0: a Needs you line's Review all button.
const TABLER_LIST_CHECK: IconNode = [
  ["path", { d: "M3.5 5.5l1.5 1.5l2.5 -2.5" }],
  ["path", { d: "M3.5 11.5l1.5 1.5l2.5 -2.5" }],
  ["path", { d: "M3.5 17.5l1.5 1.5l2.5 -2.5" }],
  ["path", { d: "M11 6l9 0" }],
  ["path", { d: "M11 12l9 0" }],
  ["path", { d: "M11 18l9 0" }],
];

export function listCheckIcon(size = 16): SVGElement {
  return decorative(TABLER_LIST_CHECK, "icon-list-check", size);
}

/** Normal rules instead of the model, in the Decision model band (2026-12-23). */
export function pauseCircleIcon(size = 16): SVGElement {
  return decorative(CirclePause, "icon-pause-circle", size);
}

/** The Preset advisor's box in the Decision model band (2026-12-23). */
export function slidersIcon(size = 16): SVGElement {
  return decorative(SlidersHorizontal, "icon-sliders", size);
}

export function messageIcon(size = 16): SVGElement {
  return decorative(TABLER_MESSAGE, "icon-message", size);
}

// Tabler's `eye` and `layout-grid` outline icons, @tabler/icons 3.46.0: the Cards panel's Hide for
// me eye and the page header's Cards button (2026-11-07).
const TABLER_EYE: IconNode = [
  ["path", { d: "M10 12a2 2 0 1 0 4 0a2 2 0 0 0 -4 0" }],
  [
    "path",
    { d: "M21 12c-2.4 4 -5.4 6 -9 6c-3.6 0 -6.6 -2 -9 -6c2.4 -4 5.4 -6 9 -6c3.6 0 6.6 2 9 6" },
  ],
];
const TABLER_LAYOUT_GRID: IconNode = [
  ["path", { d: "M4 4m0 1a1 1 0 0 1 1 -1h4a1 1 0 0 1 1 1v4a1 1 0 0 1 -1 1h-4a1 1 0 0 1 -1 -1z" }],
  ["path", { d: "M14 4m0 1a1 1 0 0 1 1 -1h4a1 1 0 0 1 1 1v4a1 1 0 0 1 -1 1h-4a1 1 0 0 1 -1 -1z" }],
  ["path", { d: "M4 14m0 1a1 1 0 0 1 1 -1h4a1 1 0 0 1 1 1v4a1 1 0 0 1 -1 1h-4a1 1 0 0 1 -1 -1z" }],
  ["path", { d: "M14 14m0 1a1 1 0 0 1 1 -1h4a1 1 0 0 1 1 1v4a1 1 0 0 1 -1 1h-4a1 1 0 0 1 -1 -1z" }],
];

export function eyeIcon(size = 16): SVGElement {
  return decorative(TABLER_EYE, "icon-eye", size);
}

export function layoutGridIcon(size = 16): SVGElement {
  return decorative(TABLER_LAYOUT_GRID, "icon-layout-grid", size);
}

export function eyeOffIcon(size = 16): SVGElement {
  return decorative(TABLER_EYE_OFF, "icon-eye-off", size);
}

// Tabler's `tool`, `terminal` and `git-merge` outline icons, @tabler/icons 3.46.0: a Needs you row's
// Fix button (a chat; a terminal for a failed unit, whose Fix ends in a command) and its Merge
// button on a ready pull request (attention.ts, 2026-11-05).
const TABLER_TOOL: IconNode = [
  [
    "path",
    { d: "M7 10h3v-3l-3.5 -3.5a6 6 0 0 1 8 8l6 6a2 2 0 0 1 -3 3l-6 -6a6 6 0 0 1 -8 -8l3.5 3.5" },
  ],
];
const TABLER_TERMINAL: IconNode = [
  ["path", { d: "M5 7l5 5l-5 5" }],
  ["path", { d: "M12 19l7 0" }],
];
const TABLER_GIT_MERGE: IconNode = [
  ["path", { d: "M7 18m-2 0a2 2 0 1 0 4 0a2 2 0 1 0 -4 0" }],
  ["path", { d: "M7 6m-2 0a2 2 0 1 0 4 0a2 2 0 1 0 -4 0" }],
  ["path", { d: "M17 12m-2 0a2 2 0 1 0 4 0a2 2 0 1 0 -4 0" }],
  ["path", { d: "M7 8l0 8" }],
  ["path", { d: "M7 8a4 4 0 0 0 4 4h4" }],
];

export function toolIcon(size = 16): SVGElement {
  return decorative(TABLER_TOOL, "icon-tool", size);
}

export function terminalIcon(size = 16): SVGElement {
  return decorative(TABLER_TERMINAL, "icon-terminal", size);
}

export function gitMergeIcon(size = 16): SVGElement {
  return decorative(TABLER_GIT_MERGE, "icon-git-merge", size);
}

// The Social card (2026-11-06, social.ts): Tabler calendar-event for its badge and tile,
// brand-linkedin and brand-youtube for a post's platform, and flame for the streak.
const TABLER_CALENDAR_EVENT: IconNode = [
  ["path", { d: "M4 5m0 2a2 2 0 0 1 2 -2h12a2 2 0 0 1 2 2v12a2 2 0 0 1 -2 2h-12a2 2 0 0 1 -2 -2z" }],
  ["path", { d: "M16 3l0 4" }],
  ["path", { d: "M8 3l0 4" }],
  ["path", { d: "M4 11l16 0" }],
  ["path", { d: "M8 15h2v2h-2z" }],
];
const TABLER_BRAND_LINKEDIN: IconNode = [
  ["path", { d: "M8 11v5" }],
  ["path", { d: "M8 8v.01" }],
  ["path", { d: "M12 16v-5" }],
  ["path", { d: "M16 16v-3a2 2 0 1 0 -4 0" }],
  ["path", { d: "M3 7a4 4 0 0 1 4 -4h10a4 4 0 0 1 4 4v10a4 4 0 0 1 -4 4h-10a4 4 0 0 1 -4 -4z" }],
];
const TABLER_BRAND_YOUTUBE: IconNode = [
  ["path", { d: "M2 8a4 4 0 0 1 4 -4h12a4 4 0 0 1 4 4v8a4 4 0 0 1 -4 4h-12a4 4 0 0 1 -4 -4v-8z" }],
  ["path", { d: "M10 9l5 3l-5 3z" }],
];
const TABLER_FLAME: IconNode = [
  [
    "path",
    {
      d: "M12 12c2 -2.96 0 -7 -1 -8c0 3.038 -1.773 4.741 -3 6c-1.226 1.26 -2 3.24 -2 5a6 6 0 1 0 12 0c0 -1.532 -1.056 -3.94 -2 -5c-1.786 3 -2.791 3 -4 2z",
    },
  ],
];

export function calendarEventIcon(size = 14): SVGElement {
  return decorative(TABLER_CALENDAR_EVENT, "icon-calendar-event", size);
}

export function linkedinIcon(size = 15): SVGElement {
  return decorative(TABLER_BRAND_LINKEDIN, "icon-linkedin", size);
}

export function youtubeIcon(size = 15): SVGElement {
  return decorative(TABLER_BRAND_YOUTUBE, "icon-youtube", size);
}

// The Activity tab's badge (2026-12-23, activityLine.ts): Tabler `activity`.
const TABLER_ACTIVITY: IconNode = [["path", { d: "M3 12h4l3 8l4 -16l3 8h4" }]];

export function pulseIcon(size = 16): SVGElement {
  return decorative(TABLER_ACTIVITY, "icon-pulse", size);
}

export function flameIcon(size = 14): SVGElement {
  return decorative(TABLER_FLAME, "icon-flame", size);
}

// The Social card's pop-out (2026-11-06, socialView.ts): Tabler arrows-maximize, settings and
// the two chevrons for the week and month arrows.
const TABLER_ARROWS_MAXIMIZE: IconNode = [
  ["path", { d: "M16 4l4 0l0 4" }],
  ["path", { d: "M14 10l6 -6" }],
  ["path", { d: "M8 20l-4 0l0 -4" }],
  ["path", { d: "M4 20l6 -6" }],
  ["path", { d: "M16 20l4 0l0 -4" }],
  ["path", { d: "M14 14l6 6" }],
  ["path", { d: "M8 4l-4 0l0 4" }],
  ["path", { d: "M4 4l6 6" }],
];
const TABLER_SETTINGS: IconNode = [
  [
    "path",
    {
      d: "M10.325 4.317c.426 -1.756 2.924 -1.756 3.35 0a1.724 1.724 0 0 0 2.573 1.066c1.543 -.94 3.31 .826 2.37 2.37a1.724 1.724 0 0 0 1.065 2.572c1.756 .426 1.756 2.924 0 3.35a1.724 1.724 0 0 0 -1.066 2.573c.94 1.543 -.826 3.31 -2.37 2.37a1.724 1.724 0 0 0 -2.572 1.065c-.426 1.756 -2.924 1.756 -3.35 0a1.724 1.724 0 0 0 -2.573 -1.066c-1.543 .94 -3.31 -.826 -2.37 -2.37a1.724 1.724 0 0 0 -1.065 -2.572c-1.756 -.426 -1.756 -2.924 0 -3.35a1.724 1.724 0 0 0 1.066 -2.573c-.94 -1.543 .826 -3.31 2.37 -2.37c1 .608 2.296 .07 2.572 -1.065z",
    },
  ],
  ["path", { d: "M9 12a3 3 0 1 0 6 0a3 3 0 0 0 -6 0" }],
];
const TABLER_CHEVRON_LEFT: IconNode = [["path", { d: "M15 6l-6 6l6 6" }]];
const TABLER_CHEVRON_RIGHT: IconNode = [["path", { d: "M9 6l6 6l-6 6" }]];

export function arrowsMaximizeIcon(size = 16): SVGElement {
  return decorative(TABLER_ARROWS_MAXIMIZE, "icon-arrows-maximize", size);
}

export function settingsIcon(size = 16): SVGElement {
  return decorative(TABLER_SETTINGS, "icon-settings", size);
}

export function chevronLeftIcon(size = 16): SVGElement {
  return decorative(TABLER_CHEVRON_LEFT, "icon-chevron-left", size);
}

/** The idea box: grow it, fold it (2026-12-22, social/ideaBox.ts). */
export function chevronDownIcon(size = 16): SVGElement {
  return decorative(TABLER_CHEVRON_DOWN, "icon-chevron-down", size);
}

export function chevronUpIcon(size = 16): SVGElement {
  return decorative([["path", { d: "M6 15l6 -6l6 6" }]], "icon-chevron-up", size);
}

export function minusIcon(size = 16): SVGElement {
  return decorative([["path", { d: "M5 12h14" }]], "icon-minus", size);
}

export function chevronRightIcon(size = 16): SVGElement {
  return decorative(TABLER_CHEVRON_RIGHT, "icon-chevron-right", size);
}

// Needs you's two header tools on a phone (2026-11-07): Tabler chevrons-down and chevrons-up.
const TABLER_CHEVRONS_DOWN: IconNode = [
  ["path", { d: "M7 7l5 5l5 -5" }],
  ["path", { d: "M7 13l5 5l5 -5" }],
];
const TABLER_CHEVRONS_UP: IconNode = [
  ["path", { d: "M7 11l5 -5l5 5" }],
  ["path", { d: "M7 17l5 -5l5 5" }],
];

// Tabler's `square` and `square-check` outline icons: the tick box in the Assigned to me chip (2026-11-18).
const TABLER_SQUARE: IconNode = [["path", { d: "M3 5a2 2 0 0 1 2 -2h14a2 2 0 0 1 2 2v14a2 2 0 0 1 -2 2h-14a2 2 0 0 1 -2 -2z" }]];
const TABLER_SQUARE_CHECK: IconNode = [
  ["path", { d: "M3 5a2 2 0 0 1 2 -2h14a2 2 0 0 1 2 2v14a2 2 0 0 1 -2 2h-14a2 2 0 0 1 -2 -2z" }],
  ["path", { d: "M9 12l2 2l4 -4" }],
];

export function squareIcon(): SVGElement {
  return decorative(TABLER_SQUARE, "icon-square", 16);
}

export function squareCheckIcon(): SVGElement {
  return decorative(TABLER_SQUARE_CHECK, "icon-square-check", 16);
}

export function chevronsDownIcon(): SVGElement {
  return decorative(TABLER_CHEVRONS_DOWN, "icon-chevrons-down", 18);
}

export function chevronsUpIcon(): SVGElement {
  return decorative(TABLER_CHEVRONS_UP, "icon-chevrons-up", 18);
}

// Tabler's `arrow-back-up` outline icon, @tabler/icons 3.46.0: the Restore button on a dismissed
// Needs you row (2026-11-08).
const TABLER_ARROW_BACK_UP: IconNode = [
  ["path", { d: "M9 14l-4 -4l4 -4" }],
  ["path", { d: "M5 10h11a4 4 0 1 1 0 8h-1" }],
];

export function restoreIcon(size = 14): SVGElement {
  return decorative(TABLER_ARROW_BACK_UP, "icon-restore", size);
}

// Tabler `download`, `photo` and `player-skip-forward` outline icons, @tabler/icons 3.46.0: the opened
// Social row's Download picture, Copy picture and Skip post (2026-11-16).
const TABLER_DOWNLOAD: IconNode = [
  ["path", { d: "M4 17v2a2 2 0 0 0 2 2h12a2 2 0 0 0 2 -2v-2" }],
  ["path", { d: "M7 11l5 5l5 -5" }],
  ["path", { d: "M12 4l0 12" }],
];
const TABLER_PHOTO: IconNode = [
  ["path", { d: "M15 8h.01" }],
  ["path", { d: "M3 6a3 3 0 0 1 3 -3h12a3 3 0 0 1 3 3v12a3 3 0 0 1 -3 3h-12a3 3 0 0 1 -3 -3v-12" }],
  ["path", { d: "M3 16l5 -5c.928 -.893 2.072 -.893 3 0l5 5" }],
  ["path", { d: "M14 14l1 -1c.928 -.893 2.072 -.893 3 0l3 3" }],
];
const TABLER_SKIP: IconNode = [
  ["path", { d: "M4 5v14l12 -9z" }],
  ["path", { d: "M20 5l0 14" }],
];

export function downloadIcon(): SVGElement {
  return decorative(TABLER_DOWNLOAD, "icon-download", 16);
}

export function photoIcon(): SVGElement {
  return decorative(TABLER_PHOTO, "icon-photo", 16);
}

export function skipIcon(): SVGElement {
  return decorative(TABLER_SKIP, "icon-skip", 16);
}

/** Delete on an open post (2026-12-22): Tabler `trash`. */
export function trashIcon(size = 16): SVGElement {
  return decorative([["path", { d: "M4 7h16M10 11v6M14 11v6M5 7l1 12a2 2 0 0 0 2 2h8a2 2 0 0 0 2 -2l1 -12M9 7v-3h6v3" }]], "icon-trash", size);
}

/** The Social view's New post button (2026-12-04). */
export function plusIcon(size = 16): SVGElement {
  return decorative(Plus, "icon-plus", size);
}

/** The DBX Tracker button (2026-12-05). */
export function sendIcon(): SVGElement {
  return decorative(Send, "icon-send", 16);
}

/** The collaborators icon on the "Before you post" strip (2026-11-29). */
export function usersIcon(): SVGElement {
  return decorative(Users, "icon-users", 16);
}

/** A GitHub issues heading in the Overview's grouped Urgent now (2026-12-10). */
export function issueIcon(size = 15): SVGElement {
  return decorative(CircleDot, "icon-issue", size);
}

// Take it on (2026-12-11): an inbox, for filing a community request in the Parking Lot.
const LUCIDE_INBOX: IconNode = [
  ["polyline", { points: "22 12 16 12 14 15 10 15 8 12 2 12" }],
  ["path", { d: "M5.45 5.11 2 12v6a2 2 0 0 0 2 2h16a2 2 0 0 0 2-2v-6l-3.45-6.89A2 2 0 0 0 16.76 4H7.24a2 2 0 0 0-1.79 1.11z" }],
];

/** The Take it on button on a community row (2026-12-11). */
export function inboxIcon(size = 16): SVGElement {
  return decorative(LUCIDE_INBOX, "icon-inbox", size);
}

/** The Dismissed bar's icon under Needs you (2026-12-15). */
export function archiveIcon(size = 16): SVGElement {
  return decorative(Archive, "icon-archive", size);
}

// The Social tab's place and calendar icons (2026-12-21), drawn as the approved picture has them.
const SOCIAL_ICONS = {
  posts: "M4 6h16v14h-16zM16 3v5M8 3v5M4 11h16",
  videos: "M3 6h18v12h-18zM10 9.5l4.5 2.5l-4.5 2.5z",
  streams: "M15 10l5 -3v10l-5 -3zM3 6h12v12h-12z",
  shorts: "M7 3h10v18h-10zM11 10l3 2l-3 2z",
  comments: "M4 5h16v11h-9l-5 4v-4h-2z",
  stats: "M4 20h16M6 16v-5M12 16v-11M18 16v-8",
  linkedin: "M4 4h16v16h-16zM8 11v5M8 8v.01M12 16v-5M16 16v-3a2 2 0 0 0 -4 0",
  youtube: "M3 6h18v12h-18zM10 9l5 3l-5 3z",
  draft: "M12 3l1.8 5.2l5.2 1.8l-5.2 1.8l-1.8 5.2l-1.8 -5.2l-5.2 -1.8l5.2 -1.8zM19 16v4M17 18h4",
} as const;

export function socialIcon(name: keyof typeof SOCIAL_ICONS, size = 19): SVGElement {
  return decorative([["path", { d: SOCIAL_ICONS[name] }]], `icon-social-${name}`, size);
}

// One video's checks (2026-12-31), drawn as the approved picture has them.
const CHECK_ICONS = {
  blog: "M5 4h11l3 3v13h-14zM8 9h6M8 13h8M8 17h5",
  lead: "M5 5h14M5 10h14M5 15h9",
  links: "M10 14a4 4 0 0 0 6 0l3 -3a4.2 4.2 0 0 0 -6 -6l-1 1M14 10a4 4 0 0 0 -6 0l-3 3a4.2 4.2 0 0 0 6 6l1 -1",
  chapters: "M8 6h12M8 12h12M8 18h12M4 6v.1M4 12v.1M4 18v.1",
  captions: "M3 6h18v12h-18zM10 10.5a2 2 0 1 0 0 3M17 10.5a2 2 0 1 0 0 3",
  playlist: SOCIAL_ICONS.videos,
  comment: "M4 5h16v11h-9l-4 4v-4h-3z",
  pinned: "M9 4h6l-1 6l3 3h-10l3 -3zM12 13v7",
  endscreen: "M3 5h18v14h-18zM6 9h5v3h-5zM14 9h4v3h-4zM6 15h12",
  thumbnail: "M3 5h18v14h-18zM3 16l5 -5l4 4l3 -3l6 6M15 9v.1",
  draft: SOCIAL_ICONS.draft,
  warn: "M12 4l9 16h-18zM12 10v4M12 17v.1",
} as const;

export function videoCheckIcon(name: keyof typeof CHECK_ICONS, size = 20): SVGElement {
  return decorative([["path", { d: CHECK_ICONS[name] }]], `icon-check-${name}`, size);
}
