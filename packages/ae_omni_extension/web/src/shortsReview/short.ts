// The Shorts review's level 4, one Short (2026-12-19; voted mockup v4a, plus v4b's amber mark on the scrub bar at
// each low who-speaks row so the eye goes there first).
//
// First screen: the player, the title choice, the low who-speaks rows with their speaker select and a Play row
// button, the "Who speaks is right" tick, Skip, Approved and Next Short. The full table, the hook and tags, the
// banner, the stills sheet and the other fix tools are folded rows below. On a phone the tick, Approved and Next
// sit in a sticky bar at the foot, and Next becomes Publish when every rule passes.
//
// Video: nothing loads until the owner presses play (the Admin Center pulls about 130 bridge parts per preview);
// the Streams site's player streams the Range route. Every packet string is set as text.

import { el } from "../dom";
import { chevronIcon } from "../icons";
import {
  type Clip,
  clipName,
  decisionOf,
  isUploaded,
  lowRows,
  MAX_FIXES,
  MAX_TITLE,
  mmss,
  nextClip,
  reviewClips,
  type Row,
  rowSeconds,
  shortStatus,
  speakerName,
  studioLink,
  titleProblems,
} from "./model";
import type { Ctx } from "./view";

/** Players already made this visit, per review (its adapter), so a redraw keeps the loaded video and its place. */
const playersOf = new WeakMap<object, Map<string, HTMLElement>>();

const chev = (): SVGElement => chevronIcon();

function button(label: string, attrs: Record<string, string | undefined>, onClick: () => void, ...extra: (Node | string)[]): HTMLButtonElement {
  const node = el("button", { type: "button", ...attrs }, el("span", {}, label), ...extra);
  node.addEventListener("click", () => {
    if (node.getAttribute("aria-disabled") === "true") return;
    onClick();
  });
  return node;
}

/** The player card: a dark box with a play button until pressed, then the preview with its scrub bar. */
function player(ctx: Ctx, clip: Clip): HTMLElement {
  const { view, adapter } = ctx;
  const sha = clip.preview?.sha256 ?? "";
  const media = !view.media_deleted && clip.preview && view.media[clip.cid]?.preview;
  // Keyed on whether the preview is there too: a Short opened before its preview arrived gets a real player after.
  const key = `${view.packet.video}/${clip.cid}/${sha}/${media ? "on" : "off"}`;
  let players = playersOf.get(adapter);
  if (!players) playersOf.set(adapter, (players = new Map()));
  const kept = players.get(key);
  if (kept) return kept;
  const box = el("div", { class: "player" });
  const length = clip.length_s || 0;
  const fill = el("i", { style: "width:0%" });
  const bar = el("div", { class: "bar", role: "slider", tabindex: "0", "aria-label": `Seek in ${clip.cid}`, "aria-valuemin": "0", "aria-valuemax": String(Math.round(length)), "aria-valuenow": "0" }, fill);
  const now = el("span", {}, "0:00");
  const ctl = el("div", { class: "ctl" }, now, bar, el("span", {}, mmss(length)));
  let video: HTMLVideoElement | null = null;
  let pendingSeek: number | null = null;
  // v4b's marks: one amber tick per low row, the first labelled, so the eye goes to it first.
  lowRows(clip).forEach((row, i) => {
    const at = rowSeconds(clip, row);
    if (!Number.isFinite(at) || !length) return;
    const left = `${Math.min(100, (at / length) * 100).toFixed(2)}%`;
    const mark = el("button", { type: "button", class: "mk", style: `left:${left}`, "aria-label": `Play row ${row.row}, a low guess at ${mmss(at)}`, title: `Row ${row.row}: low guess` });
    mark.addEventListener("click", (event) => {
      event.stopPropagation();
      seek(at, true);
    });
    bar.append(mark);
    if (i === 0) bar.append(el("span", { class: "mkl", style: `left:${left}` }, `row ${row.row} · low`));
  });
  const status = el("div", { class: "loading", role: "status", hidden: true });
  const play = el("button", { type: "button", class: "play", "aria-label": `Play ${clip.cid}` });
  if (!media) {
    play.hidden = true;
    status.hidden = false;
    status.textContent = view.media_deleted ? "The preview was cleared after publishing." : "No preview on the server yet.";
  }

  const sync = (): void => {
    if (!video) return;
    const at = video.currentTime;
    now.textContent = mmss(at);
    fill.style.width = `${length ? Math.min(100, (at / length) * 100) : 0}%`;
    bar.setAttribute("aria-valuenow", String(Math.round(at)));
  };
  // One load at a time: a second press during the download waits for the same video, never makes a second one.
  let loading: Promise<HTMLVideoElement | null> | null = null;
  const load = (): Promise<HTMLVideoElement | null> => (loading ??= fetchVideo());
  const fetchVideo = async (): Promise<HTMLVideoElement | null> => {
    if (video) return video;
    if (!media || !clip.preview) return null;
    play.hidden = true;
    status.hidden = false;
    status.textContent = "Loading the preview…";
    try {
      const url = await adapter.media(view.packet.video, clip.cid, "preview", clip.preview.sha256, (done, total) => {
        status.textContent = `Loading the preview: part ${done} of ${total}`;
      });
      const node = el("video", { playsinline: true, preload: "auto", "aria-label": `Preview of ${clip.cid}` });
      node.src = url;
      node.addEventListener("timeupdate", sync);
      node.addEventListener("click", () => (node.paused ? void node.play() : node.pause()));
      node.addEventListener("loadedmetadata", () => {
        if (pendingSeek !== null) node.currentTime = pendingSeek;
        pendingSeek = null;
      });
      box.prepend(node);
      video = node;
      status.hidden = true;
      return node;
    } catch (failure) {
      status.textContent = `The preview did not load: ${adapter.describe(failure)}`;
      play.hidden = false;
      loading = null;
      return null;
    }
  };
  const seek = (at: number, start: boolean): void => {
    void load().then((node) => {
      if (!node) return;
      if (node.readyState >= 1) node.currentTime = at;
      else pendingSeek = at;
      sync();
      if (start) void Promise.resolve(node.play()).catch(() => undefined);
    });
  };
  play.addEventListener("click", () => seek(video?.currentTime ?? 0, true));
  bar.addEventListener("click", (event) => {
    const rect = bar.getBoundingClientRect();
    if (!rect.width || !length) return;
    seek(((event.clientX - rect.left) / rect.width) * length, false);
  });
  bar.addEventListener("keydown", (event) => {
    const step = event.key === "ArrowRight" ? 2 : event.key === "ArrowLeft" ? -2 : 0;
    if (!step) return;
    event.preventDefault();
    seek(Math.max(0, Math.min(length, (video?.currentTime ?? 0) + step)), false);
  });
  box.append(play, status, ctl);
  (box as HTMLElement & { seekTo?: (at: number) => void }).seekTo = (at) => seek(at, true);
  players.set(key, box);
  return box;
}

function titleBlock(ctx: Ctx, clip: Clip, locked: boolean): HTMLElement {
  const mine = decisionOf(ctx.view, clip.cid);
  const offered = clip.titles;
  const chosen = mine.title;
  const own = chosen !== null && !offered.includes(chosen);
  const group = `title-${clip.cid}`;
  const block = el("div", { role: "radiogroup", "aria-label": `Title for ${clip.cid}` });
  block.append(el("h4", {}, "Title · pick one", el("span", {}, `Title Case, ${MAX_TITLE} max`)));
  const counter = (text: string): HTMLElement => el("span", { class: `c${[...text].length > MAX_TITLE ? " bad" : ""}` }, `${[...text].length}/${MAX_TITLE}`);
  for (const title of offered) {
    const on = chosen === title;
    const radio = el("input", { type: "radio", name: group, checked: on, disabled: locked, "aria-label": title });
    radio.addEventListener("change", () => ctx.save({ clip: clip.cid, title }));
    block.append(el("label", { class: `topt${on ? " on" : ""}` }, radio, el("span", { class: "tt", title }, title), counter(title)));
  }
  // An edited title: its own row with a text box, saved on Enter or when it loses focus.
  const input = el("input", { type: "text", class: "input", maxlength: "100", placeholder: "Or write your own title", value: own ? chosen! : "", disabled: locked, "aria-label": `Own title for ${clip.cid}` });
  const ownCount = counter(input.value);
  input.addEventListener("input", () => {
    ownCount.textContent = `${[...input.value].length}/${MAX_TITLE}`;
    ownCount.classList.toggle("bad", input.value.length > MAX_TITLE);
  });
  const commit = (): void => {
    const text = input.value.trim();
    if (text && text !== chosen) ctx.save({ clip: clip.cid, title: text });
  };
  input.addEventListener("keydown", (event) => {
    if (event.key === "Enter") commit();
  });
  input.addEventListener("change", commit);
  const ownRadio = el("input", { type: "radio", name: group, checked: own, disabled: locked, "aria-label": "Own title" });
  ownRadio.addEventListener("change", () => input.focus());
  block.append(el("label", { class: `topt${own ? " on" : ""}` }, ownRadio, input, ownCount));
  if (chosen) {
    const problems = titleProblems(chosen);
    if (problems.length) block.append(el("div", { class: "tprob", role: "alert" }, `This title ${problems.join("; ")}.`));
  }
  return block;
}

function castOptions(clip: Clip, selected: string | null): HTMLOptionElement[] {
  const options = clip.cast.map((member) => {
    const option = el("option", { value: member.key }, member.name);
    option.selected = member.key === selected;
    return option;
  });
  if (selected && !clip.cast.some((member) => member.key === selected)) options.unshift(el("option", { value: selected, selected: true }, selected));
  return options;
}

function fixesLeft(ctx: Ctx, clip: Clip): number {
  return Math.max(0, MAX_FIXES - Math.max(ctx.view.fixes[clip.cid] ?? 0, clip.fixes_used));
}

function lowBlock(ctx: Ctx, clip: Clip, play: HTMLElement, locked: boolean): HTMLElement | null {
  const lows = lowRows(clip);
  const total = clip.rows_total || clip.rows.length;
  const head = el("h4", {}, lows.length ? `Who speaks · ${lows.length} low ${lows.length === 1 ? "row" : "rows"} of ${total}` : `Who speaks · ${total} rows, none low`);
  const wrap = el("div", {}, head);
  const left = fixesLeft(ctx, clip);
  for (const row of lows) wrap.append(lowRow(ctx, clip, row, play, locked || !left));
  const shown = clip.rows.length < total ? ` (the first ${clip.rows.length})` : "";
  const table = fold(`Show all ${total} rows${shown}`, confidenceCounts(clip), rowsTable(clip));
  table.classList.add("wide");
  wrap.append(table);
  return wrap;
}

function lowRow(ctx: Ctx, clip: Clip, row: Row, play: HTMLElement, locked: boolean): HTMLElement {
  const at = rowSeconds(clip, row);
  const select = el("select", { class: "sel", "aria-label": `Speaker of row ${row.row}`, disabled: locked }, ...castOptions(clip, row.speaker));
  const fix = button(`Change to the picked speaker`, { class: "sb sm", hidden: "" }, () => ctx.fix({ cid: clip.cid, op: "row", row: row.row, name: speakerName(clip, select.value) }));
  fix.hidden = true;
  select.addEventListener("change", () => {
    fix.hidden = select.value === row.speaker;
    fix.querySelector("span")!.textContent = `Fix row ${row.row}: ${speakerName(clip, select.value)}`;
  });
  const playRow = button(`Play row ${row.row}`, { class: "sb sm", "aria-label": `Play row ${row.row} at ${mmss(at)}` }, () => (play as HTMLElement & { seekTo?: (at: number) => void }).seekTo?.(Number.isFinite(at) ? at : 0));
  return el(
    "div",
    { class: "lowb" },
    el("div", { class: "lowr" }, el("span", { class: "t" }, String(row.row)), el("span", { class: "t" }, Number.isFinite(at) ? mmss(at) : row.t), el("span", { class: "ln" }, row.line), el("span", { class: "cf" }, "low")),
    el("div", { class: "lowa" }, el("span", { class: "mu" }, "Speaker"), select, playRow, fix, el("span", { class: "hint sm" }, locked ? "No fixes left for this Short" : `A change re-renders ${clip.cid}, 2 to 3 min`)),
  );
}

function fold(summary: string, value: string, ...body: (Node | string | null)[]): HTMLElement {
  const kept = body.filter((part): part is Node | string => part !== null);
  return el("details", { class: "fold" }, el("summary", {}, el("span", { class: "one" }, summary), el("span", { class: "v", title: value }, value)), el("div", { class: "fb" }, ...kept));
}

function rowsTable(clip: Clip): HTMLElement {
  const table = el("table", { class: "ws" });
  table.append(el("colgroup", {}, el("col", { style: "width:34px" }), el("col", { style: "width:52px" }), el("col", {}), el("col", { style: "width:26%" }), el("col", { style: "width:58px" })));
  table.append(el("thead", {}, el("tr", {}, el("th", {}, "Row"), el("th", {}, "Time"), el("th", {}, "Line"), el("th", {}, "Speaker"), el("th", {}, "Guess"))));
  const body = el("tbody");
  for (const row of clip.rows) {
    const at = rowSeconds(clip, row);
    body.append(el("tr", { class: row.low ? "low" : "" }, el("td", { class: "t" }, String(row.row)), el("td", { class: "t" }, Number.isFinite(at) ? mmss(at) : row.t), el("td", {}, row.line), el("td", {}, speakerName(clip, row.speaker)), el("td", {}, row.confidence || "")));
  }
  table.append(body);
  return table;
}

function confidenceCounts(clip: Clip): string {
  const counts = new Map<string, number>();
  for (const row of clip.rows) counts.set(row.confidence || "unknown", (counts.get(row.confidence || "unknown") ?? 0) + 1);
  return [...counts].map(([name, n]) => `${n} ${name}`).join(", ");
}

function folds(ctx: Ctx, clip: Clip, locked: boolean): HTMLElement {
  const { view, adapter } = ctx;
  const total = clip.rows_total || clip.rows.length;
  const list = el("div", { class: "folds" });
  const tags = [...clip.tags, ...clip.hashtags];
  list.append(
    fold(
      "Hook, description, tags",
      `hook, ${clip.description ? "description" : "no description"}, ${tags.length} tags`,
      el("div", {}, el("b", {}, "Hook "), clip.hook || "None"),
      el("div", {}, el("b", {}, "Description "), clip.description || "None"),
      el("div", { class: "chips" }, ...tags.map((tag) => el("span", { title: tag }, tag))),
      clip.qa_line ? el("div", { class: "mu" }, clip.qa_line) : null,
    ),
  );
  // The banner: its two lines, and a Fix that re-renders it.
  const a = el("input", { type: "text", maxlength: "60", value: clip.banner?.a ?? "", disabled: locked, "aria-label": "Banner first line" });
  const b = el("input", { type: "text", maxlength: "60", value: clip.banner?.b ?? "", disabled: locked, "aria-label": "Banner second line" });
  const sendBanner = button("Fix banner", { class: "sb sm", "aria-disabled": locked ? "true" : "false" }, () => {
    if (a.value.trim() && b.value.trim()) ctx.fix({ cid: clip.cid, op: "banner", a: a.value.trim(), b: b.value.trim() });
  });
  list.append(fold("Banner text", clip.banner ? `${clip.banner.a} / ${clip.banner.b}` : "none", el("div", { class: "fixf" }, a, b, sendBanner)));
  // The stills sheet: loaded when the fold opens.
  const stills = fold("Stills sheet", "faces against names", el("span", { class: "mu" }, "Open to load the sheet."));
  if (clip.stills && !view.media_deleted && view.media[clip.cid]?.stills) {
    stills.addEventListener("toggle", () => {
      const host = stills.querySelector(".fb")!;
      if (!(stills as HTMLDetailsElement).open || host.querySelector("img")) return;
      host.replaceChildren(el("span", { class: "mu", role: "status" }, "Loading the stills sheet…"));
      adapter.media(view.packet.video, clip.cid, "stills", clip.stills!.sha256, (done, total_) => {
        host.firstElementChild!.textContent = `Loading the stills sheet: part ${done} of ${total_}`;
      }).then(
        (url) => host.replaceChildren(el("img", { class: "stills", src: url, alt: `Stills sheet of ${clip.cid}` })),
        (failure) => host.replaceChildren(el("span", { class: "mu" }, `The stills did not load: ${adapter.describe(failure)}`)),
      );
    });
  }
  list.append(stills);
  // More fix tools: set any row, swap two people.
  const rowNo = el("input", { type: "number", min: "1", max: String(total || 1), value: "1", disabled: locked, "aria-label": "Row number" });
  const rowWho = el("select", { class: "sel", disabled: locked, "aria-label": "Speaker for the row" }, ...castOptions(clip, clip.cast[0]?.key ?? null));
  const setRow = button("Set row", { class: "sb sm", "aria-disabled": locked ? "true" : "false" }, () => {
    const n = Number(rowNo.value);
    if (Number.isInteger(n) && n >= 1) ctx.fix({ cid: clip.cid, op: "row", row: n, name: speakerName(clip, rowWho.value) });
  });
  const swapA = el("select", { class: "sel", disabled: locked, "aria-label": "Swap this person" }, ...castOptions(clip, clip.cast[0]?.key ?? null));
  const swapB = el("select", { class: "sel", disabled: locked, "aria-label": "With this person" }, ...castOptions(clip, clip.cast[1]?.key ?? null));
  const swap = button("Swap", { class: "sb sm", "aria-disabled": locked ? "true" : "false" }, () => {
    if (swapA.value !== swapB.value) ctx.fix({ cid: clip.cid, op: "swap", a: speakerName(clip, swapA.value), b: speakerName(clip, swapB.value) });
  });
  const left = fixesLeft(ctx, clip);
  list.append(
    fold(
      "More fix tools",
      "set any row, swap two people",
      el("div", { class: "fixf" }, el("span", { class: "mu" }, "Row"), rowNo, rowWho, setRow),
      clip.cast.length > 1 ? el("div", { class: "fixf" }, el("span", { class: "mu" }, "Swap"), swapA, el("span", { class: "mu" }, "and"), swapB, swap) : null,
      el("div", { class: "mu" }, `${left} of ${MAX_FIXES} fixes left for ${clip.cid}. Each re-renders the Short in 2 to 3 minutes.`),
    ),
  );
  return el("div", { class: "foldw" }, el("div", { class: "lbl" }, "Folded until you need them"), list);
}

/** L4: the breadcrumb, the header, the player and the decisions, the footer and the phone's bar. */
export function drawShort(ctx: Ctx, cid: string): HTMLElement[] {
  const { view } = ctx;
  const clips = reviewClips(view);
  const at = clips.findIndex((clip) => clip.cid === cid);
  const clip = clips[at]!;
  const position = `${at + 1} of ${clips.length}`;
  const status = shortStatus(view, clip, ctx.skipped);
  const mine = decisionOf(view, cid);
  const uploaded = isUploaded(view, clip);
  const locked = uploaded || !!clip.not_drawn || ctx.busy;

  const prev = clips[(at - 1 + clips.length) % clips.length]!;
  const next = clips[(at + 1) % clips.length]!;
  const pager = el(
    "div",
    { class: "right" },
    clips.length > 1 ? button(prev.cid, { class: "sb sm", "aria-label": `Previous Short, ${prev.cid}` }, () => ctx.goShort(prev.cid)) : null,
    el("span", { class: "of mu" }, position),
    clips.length > 1 ? button(next.cid, { class: "sb sm", "aria-label": `Next Short, ${next.cid}` }, () => ctx.goShort(next.cid), chev()) : null,
  );
  pager.firstElementChild?.prepend(el("span", { class: "flip" }, chev()));
  const crumb = el("nav", { class: "crumb", "aria-label": "Breadcrumb" }, ctx.backButton("Shorts", ctx.goHub), el("div", { class: "trail" }, ...ctx.crumbTrail(`${cid}, ${position}`)), pager);

  const tags: HTMLElement[] = [];
  if (uploaded) tags.push(el("span", { class: "tag grn" }, "On YouTube"));
  else if (clip.not_drawn) tags.push(el("span", { class: "tag gry" }, "Plain only"));
  else {
    if (mine.approved) tags.push(el("span", { class: "tag grn" }, "Approved"));
    if (lowRows(clip).length && !mine.speakers_ok) tags.push(el("span", { class: "tag amb" }, "Who speaks not ticked"));
    else if (!mine.approved) tags.push(el("span", { class: "tag gry" }, status.tag));
  }
  const name = clipName(clip);
  const head = el(
    "div",
    { class: "sh panel" },
    el("span", { class: `tag ${view.packet.channel}` }, view.packet.channel.toUpperCase()),
    el("h2", { class: "one", title: name }, name),
    el("span", { class: "when" }, `${Math.round(clip.length_s)} s · rank ${clip.rank}`),
    el("span", { class: "shr" }, ...tags),
  );

  const play = player(ctx, clip);
  const meta = el("div", { class: "meta" }, el("span", {}, el("b", { class: clip.qa_pass ? "" : "bad" }, clip.qa_pass ? "QA pass" : "QA check failed")), el("span", {}, `Cast · ${clip.cast.length}`));
  if (uploaded && clip.youtube_id) {
    const link = studioLink(clip.youtube_id);
    if (link) meta.append(button("Open in Studio", { class: "lk" }, () => ctx.adapter.open(link)));
  }
  const left = el("section", { class: "pc panel", "aria-label": "Preview" }, play, meta);

  const dc = el("section", { class: "dc panel", "aria-label": "Decisions" });
  if (clip.not_drawn) dc.append(el("div", { class: "msgline" }, `Not drawn, so it cannot be approved: ${clip.not_drawn}`));
  if (uploaded) dc.append(el("div", { class: "msgline ok" }, "Already on YouTube. Open it in Studio to change it there."));
  dc.append(titleBlock(ctx, clip, locked), lowBlock(ctx, clip, play, locked) ?? el("span", { hidden: true }));

  const lowOpen = lowRows(clip).length > 0 && !mine.speakers_ok;
  const tick = (cls: string): HTMLElement => {
    const box = el("input", { type: "checkbox", checked: mine.speakers_ok, disabled: locked });
    box.addEventListener("change", () => ctx.save({ clip: cid, speakers_ok: box.checked }));
    return el("label", { class: `${cls}${lowOpen ? " ask" : ""}` }, box, el("span", { class: "one" }, "Who speaks is right"));
  };
  const approve = (): HTMLButtonElement =>
    mine.approved
      ? button("Approved", { class: "sb on", "aria-pressed": "true", "aria-label": `Approved; press to undo for ${cid}`, "aria-disabled": locked ? "true" : "false" }, () => ctx.save({ clip: cid, approved: false }), el("span", { class: "undo sm" }, "undo"))
      : button("Approve", { class: "sb", "aria-pressed": "false", "aria-label": `Approve ${cid}`, "aria-disabled": locked ? "true" : "false" }, () => ctx.save({ clip: cid, approved: true }));
  const target = nextClip(view, cid, ctx.skipped);
  const nextBtn = (short: boolean): HTMLButtonElement =>
    target
      ? button(short ? "Next" : `Next Short: ${target}`, { class: "sb p", "aria-label": `Next Short, ${target}` }, () => ctx.goShort(target), chev())
      : short && ctx.canPublish
        ? button("Publish", { class: "sb p", "aria-label": "Queue the publish for the box" }, () => ctx.publish(), chev())
        : button("Back to the list", { class: "sb p" }, () => ctx.goHub(), chev());
  const still = !mine.speakers_ok ? `the one thing ${cid} still needs` : !mine.title ? "pick a title first" : "";
  const confirm = el(
    "div",
    { class: "confirm" },
    tick(""),
    still && !locked ? el("span", { class: "mu sm" }, still) : null,
    el("span", { class: "r" }, !locked ? button("Skip this Short", { class: "sb q" }, () => {
      ctx.skip(cid);
      const after = nextClip(view, cid, ctx.skipped);
      if (after) ctx.goShort(after);
      else ctx.goHub();
    }) : null, locked ? null : approve(), nextBtn(false)),
  );
  dc.append(confirm, folds(ctx, clip, locked));

  const bar = el("div", { class: "abar", role: "group", "aria-label": "Decide this Short" }, tick(""), locked ? null : approve(), nextBtn(true));
  const message = ctx.message();
  // On a phone the bar above replaces the footer (review.css hides .l4f below 520 px).
  const footer = ctx.footer(cid);
  footer.classList.add("l4f");
  return [crumb, head, message ?? el("span", { hidden: true }), el("div", { class: "l4" }, left, dc), bar, footer];
}
