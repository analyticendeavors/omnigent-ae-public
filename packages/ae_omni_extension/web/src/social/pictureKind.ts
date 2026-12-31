// "Pictures to make" (2026-12-22): which kind of picture the box makes for a post, and how many. The row stands under
// New post's idea and counts for the idea, for the cards below it, and for a draft asked for on a post's own screen.
// The kinds are one list: a new one is one line here, once the server takes its name.

import type { ExtensionContext } from "@omnigent/extension-sdk";
import type { SocialAskExtras } from "../api";
import { el, replaceChildren } from "../dom";
import { minusIcon, playIcon, plusIcon } from "../icons";

export interface PictureKind {
  /** The server's `picture_style`. */
  id: string;
  name: string;
  line: string;
  /** The most the box makes in one go, and why it is not five. */
  most: number;
  why?: string;
  art: () => SVGElement;
}

const MOST = 5;
const START = 3;

type Shape = [tag: string, attrs: Record<string, string | number>, text?: string];
/** A small drawing from shapes: no file to load, and nothing in it is anyone's real picture. */
function draw(back: string, shapes: Shape[]): SVGElement {
  const make = (tag: string, attrs: Record<string, string | number>, text?: string): SVGElement => {
    const node = document.createElementNS("http://www.w3.org/2000/svg", tag);
    for (const [name, value] of Object.entries(attrs)) node.setAttribute(name, String(value));
    if (text) node.textContent = text;
    return node;
  };
  const svg = make("svg", { viewBox: "0 0 160 100", preserveAspectRatio: "xMidYMid slice", "aria-hidden": "true", focusable: "false" });
  svg.append(make("rect", { width: 160, height: 100, fill: back }), ...shapes.map((s) => make(...s)));
  return svg;
}
const box = (x: number, y: number, w: number, h: number, fill: string, stroke: string): Shape => ["rect", { x, y, width: w, height: h, rx: 5, fill, stroke, "stroke-width": 1.2 }];
const word = (x: number, y: number, text: string, fill: string, size = 8, more = {}): Shape => ["text", { x, y, fill, "font-size": size, "font-weight": 600, "text-anchor": "middle", ...more }, text];
const line = (d: string, stroke: string, width = 1.6, more = {}): Shape => ["path", { d, fill: "none", stroke, "stroke-width": width, "stroke-linecap": "round", "stroke-linejoin": "round", ...more }];

const NAVY = "#0d1730";
const CARD = "#16233f";
const TEAL = "#2dd4bf";
const VIOLET = "#a78bfa";
const AMBER = "#fbbf24";
const PAPER = "#fdf6e6";
const INK = "#33415c";
const HAND = { "font-family": "'Segoe Print', 'Bradley Hand', 'Comic Sans MS', cursive" };

const diagram = (): SVGElement =>
  draw(NAVY, [
    line("M66 32h28M66 70h28", TEAL),
    line("M90 28l5 4l-5 4M90 66l5 4l-5 4", TEAL),
    box(14, 18, 52, 28, CARD, VIOLET),
    box(14, 56, 52, 28, CARD, VIOLET),
    box(96, 18, 50, 28, CARD, TEAL),
    box(96, 56, 50, 28, CARD, TEAL),
    word(40, 35, "Orders", "#e5e7eb"),
    word(40, 73, "Stock", "#e5e7eb"),
    word(121, 35, "Model", "#e5e7eb"),
    word(121, 73, "Report", "#e5e7eb"),
  ]);
const animated = (): SVGElement =>
  draw(NAVY, [
    line("M44 27h72a14 14 0 0 1 14 14v18a14 14 0 0 1 -14 14h-72a14 14 0 0 1 -14 -14v-18a14 14 0 0 1 14 -14z", AMBER, 1.8, { "stroke-dasharray": "5 5", class: "st-np-loop" }),
    box(12, 16, 42, 23, CARD, TEAL),
    box(106, 16, 42, 23, CARD, VIOLET),
    box(12, 61, 42, 23, CARD, "#4ade80"),
    word(33, 30, "Ask", "#e5e7eb"),
    word(127, 30, "Look", "#e5e7eb"),
    line("M22 78v-5M29 78v-9M36 78v-7M43 78v-11", "#4ade80", 3.4),
  ]);
const sketch = (): SVGElement =>
  draw(PAPER, [
    line("M15 24c14-2 30 1 43-1c1 16-1 32 0 51c-15 2-29-1-43 1c1-18-1-34 0-51z", "#7c5cd6", 1.6),
    line("M99 23c16 1 31-1 45 1c-1 10 1 18 0 25c-15 1-30-1-45 0c1-9-1-17 0-26zM100 58c15-1 30 1 44 0c1 8-1 14 0 21c-15 1-30-2-45 0c1-7 0-14 1-21z", INK, 1.5),
    line("M63 47c8-8 18-11 30-10M86 32l8 5l-7 6M64 54c9 7 17 13 29 14M87 62l7 6l-8 5", "#ea7317", 1.8),
    line("M22 58c4-7 8 3 12-5s7-2 16-9", "#2563eb", 1.7),
    word(36, 38, "beans", INK, 10, HAND),
    word(121, 40, "roast", INK, 9, HAND),
    word(121, 72, "brew", INK, 9, HAND),
  ]);
/** A solid block: the middle of its top face, half its width, its height, and its three shades with a lighter edge. */
const block = (x: number, y: number, half: number, tall: number, [top, left, right, edge]: string[]): Shape[] => {
  const q = half / 2;
  const face = (d: string, fill: string): Shape => ["path", { d, fill, stroke: edge, "stroke-width": 0.9, "stroke-linejoin": "round" }];
  return [
    face(`M${x - half} ${y}L${x} ${y + q}V${y + q + tall}L${x - half} ${y + tall}z`, left),
    face(`M${x + half} ${y}L${x} ${y + q}V${y + q + tall}L${x + half} ${y + tall}z`, right),
    face(`M${x} ${y - q}L${x + half} ${y}L${x} ${y + q}L${x - half} ${y}z`, top),
  ];
};
const isometric = (): SVGElement =>
  draw(NAVY, [
    ...block(54, 66, 38, 9, ["#d9b32f", "#a8841f", "#7d6217", "#f0d77a"]),
    ...block(54, 48, 38, 7, ["#7d6bb0", "#5c4f8a", "#443b69", "#b5a6e0"]),
    ...block(54, 31, 38, 7, ["#12a5a3", "#0b7a79", "#085a5a", "#6fdcd6"]),
    line("M92 52c14 0 8 12 22 12", TEAL, 1.6, { "stroke-dasharray": "4 4" }),
    ["circle", { cx: 92, cy: 52, r: 2.4, fill: TEAL }],
    ...block(131, 45, 18, 26, ["#4a9fe0", "#2f74ab", "#235681", "#a3d2f7"]),
    ["circle", { cx: 114, cy: 64, r: 2.4, fill: TEAL }],
  ]);
const illustration = (): SVGElement =>
  draw("#1b8a93", [
    ["circle", { cx: 116, cy: 31, r: 13, fill: "#ffd58a" }],
    ["path", { d: "M0 62c26-20 44-22 66-6c20-16 48-18 94 4v40H0z", fill: "#14626f" }],
    ["path", { d: "M0 76c40-10 90-8 160-2v26H0z", fill: "#0c4350" }],
    ["path", { d: "M46 72h44l-8 12H55z", fill: "#e2803a" }],
    ["path", { d: "M67 70V38l21 27H67zM64 70V45L50 65h14z", fill: "#fdf3dc" }],
    line("M12 88c6-3 10-3 16 0M104 90c6-3 10-3 16 0M126 82c5-2 9-2 14 0", "#5fc5c4", 1.6),
  ]);
const mix = (): SVGElement =>
  draw("#0a1224", [
    box(8, 8, 70, 40, NAVY, "#2c3a54"),
    box(16, 20, 20, 15, CARD, VIOLET),
    box(50, 20, 20, 15, CARD, TEAL),
    line("M37 27.500h11M45 24.500l3.500 3l-3.500 3", TEAL, 1.3),
    box(82, 8, 70, 40, PAPER, PAPER),
    line("M92 19c9-1 14 1 21 0c1 7-1 12 0 18c-8 1-13-1-21 0c1-7-1-11 0-18zM118 28c6-4 9-4 14-3M128 21l5 4l-5 4", "#ea7317", 1.5),
    ["circle", { cx: 142, cy: 27, r: 5, fill: "none", stroke: INK, "stroke-width": 1.4 }],
    box(8, 52, 70, 40, "#1b8a93", "#1b8a93"),
    ["circle", { cx: 62, cy: 63, r: 6, fill: "#ffd58a" }],
    ["path", { d: "M8 80c18-14 30-10 40-3c12-7 20-6 30-1v11a5 5 0 0 1 -5 5h-60a5 5 0 0 1 -5 -5z", fill: "#0c4350" }],
    box(82, 52, 70, 40, NAVY, "#2c3a54"),
    line("M96 82v-9M107 82v-16M118 82v-12M129 82v-21M140 82v-15", "#4ade80", 5),
  ]);

/** Kinds whose pictures each take the box long. */
const SLOW = { most: 2, why: "At most 2: each one takes long to make" };
export const PICTURE_KINDS: PictureKind[] = [
  { id: "mix", name: "Mix", line: "Rocky picks", most: MOST, art: mix },
  { id: "diagram", name: "Diagram", line: "Your Diagram Tool", most: MOST, art: diagram },
  { id: "animated", name: "Animated", line: "A moving loop", ...SLOW, art: animated },
  { id: "sketch", name: "Sketch", line: "Drawn by hand", most: MOST, art: sketch },
  { id: "isometric", name: "Isometric", line: "Solid 3D objects", most: 4, why: "At most 4: each one is another object", art: isometric },
  { id: "illustration", name: "Illustration", line: "A painted scene", ...SLOW, art: illustration },
];

/** In the SDK's `storage.user`: this device's own store (the frame has no localStorage). */
const KEY = "social.pictures";
/** The kind and the count used last; *off*: no pictures, which only lasts while the page does. */
const last = { id: PICTURE_KINDS[0].id, count: START };
let off = false;
let store: ExtensionContext["storage"]["user"] | null = null;
let loading: Promise<void> | null = null;
/** One was picked before the stored one was read: the pick wins. */
let picked = false;

const kindOf = (id: string): PictureKind => PICTURE_KINDS.find((k) => k.id === id) ?? PICTURE_KINDS[0];

/** Read what this device used last, once. */
export function loadPictureKind(context: ExtensionContext): Promise<void> {
  store = context.storage?.user ?? null;
  return (loading ??= (async () => {
    const raw = (await store?.get<unknown>(KEY).catch(() => null)) as { id?: unknown; count?: unknown } | null | undefined;
    if (picked || !raw) return;
    if (typeof raw.id === "string") last.id = kindOf(raw.id).id;
    if (Number.isInteger(raw.count)) last.count = Math.min(Math.max(raw.count as number, 1), MOST);
  })());
}

function keep(id: string, count: number): void {
  picked = true;
  Object.assign(last, { id, count });
  void store?.set(KEY, { id, count }).catch(() => undefined); // else it is remembered while the page is open
}

/** Tests start clean. */
export const resetPictureKind = (): void => {
  Object.assign(last, { id: PICTURE_KINDS[0].id, count: START });
  off = picked = false;
  loading = null;
};

/** What a request says about its pictures. *row*: it is asked for where the row is on screen, so "no pictures" counts. */
export function pictureFields(can: boolean, row = false): SocialAskExtras & { pictures: boolean } {
  if (!can || (row && off)) return { pictures: false };
  const { id, count } = last;
  return { pictures: true, picture_style: id, picture_count: Math.min(count, kindOf(id).most) };
}

export interface PictureRow {
  node: HTMLElement;
  draw: () => void;
}

/** The tiles and "How many". *changed*: another kind or count was picked. *locked*: a save runs, so nothing can be picked. */
export function pictureRow(changed: () => void, locked: () => boolean): PictureRow {
  const count = el("output", { class: "st-np-step-n", "aria-live": "polite" });
  const why = el("span", { class: "st-np-why", role: "status" });
  const step = (by: number, label: string, icon: SVGElement) => {
    const b = el("button", { type: "button", class: "st-np-step-b", "aria-label": label, title: label }, icon);
    b.addEventListener("click", () => {
      const { id, count: had } = last;
      const { most } = kindOf(id);
      const next = Math.min(had, most) + by;
      if (next < 1 || next > most) return;
      keep(id, next);
      drawRow();
      // The button that just reached its end is off now: the focus goes to the other one.
      if (b.disabled) (b === less ? more : less).focus();
      changed();
    });
    return b;
  };
  const less = step(-1, "One picture less", minusIcon(16));
  const more = step(1, "One picture more", plusIcon(16));
  const stepper = el("div", { class: "st-np-step", role: "group", "aria-label": "How many pictures" }, less, count, more);
  const many = el("div", { class: "st-np-many" }, el("span", {}, "How many"), stepper);
  const tiles = PICTURE_KINDS.map((kind) => {
    const pic = el("span", { class: "st-np-tile-p" }, kind.art(), kind.id === "animated" ? el("span", { class: "st-np-play" }, playIcon()) : null);
    const b = el("button", { type: "button", class: "st-np-tile", "data-kind": kind.id }, pic, el("b", {}, kind.name), el("small", {}, kind.line));
    b.addEventListener("click", () => {
      const now = last;
      off = !off && now.id === kind.id;
      if (!off) keep(kind.id, now.count);
      drawRow();
      changed();
    });
    return b;
  });
  const node = el(
    "section",
    { class: "st-np-pics", "aria-label": "Pictures to make" },
    el("div", { class: "st-np-pics-h" }, el("h3", { class: "st-np-h" }, "Pictures to make"), why, many),
    el("div", { class: "st-np-tiles", role: "group", "aria-label": "Kind of picture" }, ...tiles),
  );
  function drawRow(): void {
    const { id, count: wanted } = last;
    const kind = kindOf(id);
    const n = Math.min(wanted, kind.most);
    many.hidden = off;
    if (count.textContent !== String(n)) count.textContent = String(n);
    less.disabled = locked() || n <= 1;
    more.disabled = locked() || n >= kind.most;
    const say = off ? "No pictures: the box writes the text only" : n >= kind.most ? (kind.why ?? "") : "";
    if (why.textContent !== say) replaceChildren(why, [say]);
    tiles.forEach((b, i) => {
      b.disabled = locked();
      const on = !off && PICTURE_KINDS[i].id === last.id;
      b.classList.toggle("is-on", on);
      b.setAttribute("aria-pressed", String(on));
      b.title = on ? "Press again for no pictures" : `Make ${PICTURE_KINDS[i].name === "Mix" ? "a mix of kinds" : `the pictures this way: ${PICTURE_KINDS[i].line.toLowerCase()}`}. The posts below use it too`;
    });
  }
  drawRow();
  return { node, draw: drawRow };
}
