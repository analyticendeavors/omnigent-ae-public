// The Shorts review's controller and its level 3, the stream's checklist hub (2026-12-19; voted mockup v3a).
//
// Levels: the list of streams under review (Streams site only; the Admin Center enters from a Needs you row or a
// rail card), L3 one stream's Shorts (the hub), L4 one Short (short.ts). L3 replaces the Social tab body and L4
// replaces L3; Back and Esc go up one level, and L3's Back leaves through deps.exit (the tab, at its scroll).
//
// Saves are optimistic, like the livestream schedule: the decision changes on the page at once, the POST goes out
// with the stream's rev, and a refusal puts it back with the server's words. Saves run one at a time so each
// quotes the rev the one before it got. A 409 with the current stream (someone else saved) reloads it and says so
// in one line. While a job is queued or running the stream is read again every 15 s, so the box's reply shows.
//
// Every packet string reaches the page as a text node (dom.ts el); nothing here builds markup.

import { el } from "../dom";
import { chevronIcon } from "../icons";
import type { ReviewAdapter } from "./adapter";
import {
  type Choice,
  type Clip,
  clipFacts,
  clipName,
  clock,
  dayPlan,
  type FixSpec,
  firstTarget,
  HOST_NAMES,
  isOff,
  jobLine,
  lastPublish,
  nextUpLine,
  openJob,
  progress,
  publishLabel,
  publishProblems,
  reviewClips,
  shortStatus,
  type Step,
  type StreamSummary,
  type StreamView,
  streamDay,
  streamShortName,
  streamSteps,
  studioLink,
  tomorrowPacific,
  applyChoice,
  approvedIds,
} from "./model";
import { drawShort } from "./short";
import "./review.css";

export const JOB_POLL_MS = 15_000;

export interface ReviewDeps {
  adapter: ReviewAdapter;
  /** Leave the review from L3 (the Admin Center's Social tab). Without it L3's Back opens the stream list. */
  exit?: () => void;
  /** The name of the page the review sits in: "Social". */
  parent?: string;
  now?: () => Date;
}

export type Level = "list" | "hub" | "short";

export interface Review {
  root: HTMLElement;
  /** Open one stream: at its first Short that needs attention (deep) or at the hub. */
  open(video: string, at?: { deep?: boolean; cid?: string }): Promise<void>;
  /** The streams under review (the Streams site's first screen). */
  openList(): Promise<void>;
  level(): Level;
  stop(): void;
}

/** The pieces short.ts draws with: the stream, the saves and the moves. */
export interface Ctx {
  view: StreamView;
  adapter: ReviewAdapter;
  skipped: Set<string>;
  busy: boolean;
  save(choice: Choice): void;
  fix(spec: FixSpec): void;
  skip(cid: string): void;
  goShort(cid: string): void;
  goHub(): void;
  footer(current: string | null): HTMLElement;
  /** Publish can be pressed now: every rule passes, no job is waiting and nothing is saving. */
  canPublish: boolean;
  /** The footer's Publish, with the chosen start date. */
  publish(): void;
  crumbTrail(extra: string | null): HTMLElement[];
  backButton(label: string, onBack: () => void): HTMLElement;
  message(): HTMLElement | null;
}

const btn = (label: string, attrs: Record<string, string | boolean | undefined>, onClick: () => void, ...extra: (Node | string)[]): HTMLButtonElement => {
  const node = el("button", { type: "button", ...attrs }, el("span", {}, label), ...extra);
  node.addEventListener("click", (event) => {
    if (node.getAttribute("aria-disabled") === "true") {
      event.preventDefault();
      return;
    }
    onClick();
  });
  return node;
};

const chev = (): SVGElement => chevronIcon();

const circle = (tone: "ok" | "warn" | "open"): HTMLElement =>
  el("span", { class: `sc${tone === "ok" ? " ok" : tone === "warn" ? " warn" : ""}`, "aria-hidden": "true" }, tone === "warn" ? "!" : "");

const tagFor = (text: string, tone: string): HTMLElement => el("span", { class: `tag ${tone}` }, text);

export function createReview(deps: ReviewDeps): Review {
  const { adapter } = deps;
  const parent = deps.parent ?? "Social";
  const now = deps.now ?? (() => new Date());
  const root = el("div", { class: "srv", role: "region", "aria-label": "Shorts review" });

  let level: Level = "list";
  let video: string | null = null;
  let view: StreamView | null = null;
  let cid: string | null = null;
  let list: StreamSummary[] | null = null;
  let error: string | null = null;
  let off = false;
  let note: { text: string; kind: "ok" | "err" | "info" } | null = null;
  let startDate: string | null = null;
  let datePop = false;
  let busy = false;
  let openStep: string | null = null;
  let pollTimer: ReturnType<typeof setTimeout> | null = null;
  let stopped = false;
  let chain: Promise<unknown> = Promise.resolve();
  /** Bumped on every refusal: a save queued before it is dropped, never sent on a rev the owner has not seen. */
  let generation = 0;
  /** Thumbnail nodes by video, cid and sha256, kept across draws so a redraw never fetches one again. */
  const thumbs = new Map<string, HTMLElement>();
  const skipped = new Map<string, Set<string>>();
  const skippedOf = (id: string): Set<string> => {
    let set = skipped.get(id);
    if (!set) skipped.set(id, (set = new Set()));
    return set;
  };

  const say = (text: string, kind: "ok" | "err" | "info" = "info"): void => {
    note = { text, kind };
  };

  /** Shown: in the page and under no hidden ancestor (an Admin Center tab switch, the Streams site's Schedule). */
  const visible = (): boolean => root.isConnected && !root.closest("[hidden]");

  const schedulePoll = (): void => {
    if (pollTimer) clearTimeout(pollTimer);
    pollTimer = null;
    if (stopped || !view || !openJob(view)) return;
    pollTimer = setTimeout(() => {
      if (stopped || !video) return;
      if (!visible()) schedulePoll(); // no read while hidden; look again next tick
      else void reload(false);
    }, JOB_POLL_MS);
  };

  /** A text control the owner is typing in, or has typed in without saving: a poll must not draw over it. */
  const typing = (): boolean => {
    const active = document.activeElement;
    if (active && root.contains(active) && /^(INPUT|TEXTAREA)$/.test(active.tagName) && (active as HTMLInputElement).type !== "checkbox" && (active as HTMLInputElement).type !== "radio") return true;
    for (const field of root.querySelectorAll<HTMLInputElement | HTMLTextAreaElement>("textarea, input:not([type]), input[type=text]")) if (field.value !== field.defaultValue) return true;
    return false;
  };

  const reload = async (loudly: boolean): Promise<void> => {
    if (!video) return;
    const asked = video;
    try {
      const answer = await adapter.read(asked);
      if (asked !== video) return;
      if (!loudly && view && !isOff(answer) && (typing() || JSON.stringify(answer) === JSON.stringify(view))) {
        // A poll with nothing new, or one that would wipe what the owner is typing: keep the screen as it is.
        if (!typing()) view = answer;
        schedulePoll();
        return;
      }
      if (isOff(answer)) {
        off = true;
        view = null;
      } else {
        off = false;
        view = answer;
        error = null;
      }
    } catch (failure) {
      if (asked !== video) return;
      if (loudly || !view) error = adapter.describe(failure);
    }
    draw();
    schedulePoll();
  };

  /**
   * A refusal for stream *target*: every save still queued is dropped. A stale rev shows the fresh state (the 409's
   * own, else a reload) with a one-line note; any other refusal rolls the decisions back and keeps the newest rev.
   * An answer for a stream the owner has left changes nothing.
   */
  const refused = async (target: string, failure: unknown, decisions: StreamView["decisions"] | null): Promise<void> => {
    generation++;
    if (video !== target) return;
    const fresh = adapter.staleState(failure);
    if ((fresh && fresh.packet.video === target) || adapter.status(failure) === 409) {
      if (fresh && fresh.packet.video === target) view = fresh;
      else await reload(true);
      if (video !== target) return;
      say("This review changed elsewhere since you opened it; reloaded. Check it and try again.", "err");
    } else {
      if (decisions && view) view = { ...view, decisions };
      say(adapter.describe(failure), "err");
    }
    draw();
    schedulePoll();
  };

  const save = (choice: Choice): void => {
    if (!view || !video) return;
    const before = view.decisions;
    view = { ...view, decisions: applyChoice(view.decisions, choice) };
    note = null;
    draw();
    const target = video;
    const mine = generation;
    chain = chain.then(async () => {
      if (!view || video !== target || mine !== generation) return;
      try {
        const answer = await adapter.decide(target, view.rev, choice);
        if (view && video === target && mine === generation) view = { ...view, rev: answer.rev };
      } catch (failure) {
        if (mine === generation) await refused(target, failure, before);
      }
    });
  };

  const queue = (send: (rev: number) => Promise<{ rev: number; job?: string }>, done: string): void => {
    if (!view || !video || busy) return;
    busy = true;
    note = null;
    draw();
    const target = video;
    const mine = generation;
    chain = chain.then(async () => {
      try {
        if (!view || video !== target || mine !== generation) return;
        await send(view.rev);
        if (video !== target) return;
        say(done, "ok");
        await reload(true);
      } catch (failure) {
        await refused(target, failure, null);
      } finally {
        busy = false;
        draw();
      }
    });
  };

  const doPublish = (): void => {
    if (!view || !video) return;
    const target = video;
    queue((rev) => adapter.publish(target, rev, startDate, []), "Publish queued. The box takes it within a few minutes.");
  };

  const doFix = (spec: FixSpec): void => {
    if (!view || !video) return;
    const target = video;
    queue((rev) => adapter.fix(target, rev, spec), `Fix queued for ${spec.cid}; the box re-renders it in 2 to 3 minutes.`);
  };

  // ── shared pieces ───────────────────────────────────────────────────────────────────────────

  const backButton = (label: string, onBack: () => void): HTMLElement => {
    const wide = el("button", { type: "button", class: "sb sm back", "aria-label": `Back to ${label}`, title: `Back to ${label}` }, el("span", { class: "flip" }, chev()));
    wide.addEventListener("click", onBack);
    const phone = el("button", { type: "button", class: "sb q pb", "aria-label": `Back to ${label}` }, el("span", { class: "flip" }, chev()), el("span", {}, label));
    phone.addEventListener("click", onBack);
    const frag = el("span", { class: "backs" }, wide, phone);
    frag.style.display = "contents";
    return frag;
  };

  const leaveHub = (): void => {
    if (deps.exit) deps.exit();
    else void openList();
  };

  const crumbTrail = (extra: string | null): HTMLElement[] => {
    if (!view) return [];
    const p = view.packet;
    const parentLink = btn(parent, { class: "lk" }, leaveHub);
    const streamName = `${streamDay(p.made_at)}, ${streamShortName(p.title)}`;
    const streamLink = extra ? btn(streamName, { class: "lk", title: p.title }, goHub) : el("b", { class: "one", title: p.title }, streamName);
    const items: HTMLElement[] = [parentLink, el("i", {}, "/"), streamLink, el("i", {}, "/")];
    if (extra) items.push(btn("Shorts", { class: "lk" }, goHub), el("i", {}, "/"), el("b", {}, extra));
    else items.push(el("b", {}, "Shorts"));
    return items;
  };

  const message = (): HTMLElement | null => {
    if (!note) return null;
    return el("div", { class: `msgline ${note.kind}`, role: note.kind === "err" ? "alert" : "status" }, note.text);
  };

  const footer = (current: string | null): HTMLElement => {
    const v = view!;
    const skips = skippedOf(v.packet.video);
    const job = openJob(v);
    const last = lastPublish(v);
    const problems = publishProblems(v, startDate, now());
    const ready = !problems.length && !job && !busy;
    const n = approvedIds(v).length;
    const total = reviewClips(v).length;
    const l1 = el("div", { class: "l1" }, el("b", {}, `${n} of ${total} approved`), el("span", { class: "mu" }, "(6 max)"));
    if (job) l1.append(tagFor(job.state === "queued" ? "Queued" : "Publishing", "gry"));
    else if (last && last.state === "done" && !last.done) l1.append(tagFor(`Refused ${clock(last.finished_at ?? last.at)}`, "red"));
    else if (last && last.state === "failed") l1.append(tagFor(`Failed ${clock(last.finished_at ?? last.at)}`, "red"));
    else if (last && last.done) l1.append(tagFor(`Published ${clock(last.finished_at ?? last.at)}`, "grn"));
    const sum = el("div", { class: "sum" }, l1);
    if (job) sum.append(el("div", { class: "state mu" }, jobLine(job)));
    else if (problems.length) sum.append(el("div", { class: "why" }, `${capital(problems.join("; "))}.${last && !last.done && last.kind === "publish" ? " Nothing uploaded." : ""}`));
    else sum.append(el("div", { class: "state mu" }, "Ready. Publish queues it for the box."));

    const go = el("div", { class: "go" });
    const dateBtn = btn(startDate ? `Start ${shortDay(startDate)}` : "Start date", { class: "sb", "aria-expanded": datePop ? "true" : "false", "aria-haspopup": "dialog" }, () => {
      datePop = !datePop;
      draw();
    }, chevDown());
    go.append(dateBtn);
    if (datePop) {
      const input = el("input", { type: "date", min: tomorrowPacific(now()), value: startDate ?? tomorrowPacific(now()), "aria-label": "First day to publish" });
      const pop = el(
        "div",
        { class: "datepop panel", role: "dialog", "aria-label": "Start date" },
        el("label", { class: "mu" }, "First Short goes up on", input),
        el("div", { class: "row" }),
      );
      const setIt = btn("Set", { class: "sb sm p" }, () => {
        startDate = input.value || null;
        datePop = false;
        draw();
      });
      const clear = btn("Box picks", { class: "sb sm" }, () => {
        startDate = null;
        datePop = false;
        draw();
      });
      pop.lastElementChild!.append(clear, setIt);
      go.append(pop);
    }
    const pub = btn(publishLabel(v), { class: "sb p", "aria-disabled": ready ? "false" : "true", title: ready ? "Queue the publish for the box" : problems.length ? capital(problems.join("; ")) : job ? "A job is already waiting or running" : "" }, doPublish, chev());
    go.append(pub);

    const bits: HTMLElement[] = [];
    if (current === null) {
      bits.push(sum);
      const start = startDate ?? tomorrowPacific(now());
      const slots = el("div", { class: "slots", "aria-label": "Day plan, one a day" });
      for (const slot of dayPlan(v, start, skips).slice(0, 4)) {
        slots.append(el("div", { class: `slot ${slot.tone}`, title: `${slot.day}: ${slot.cid} ${slot.note}` }, el("b", {}, slot.day), el("span", {}, `${slot.cid} · ${slot.note}`)));
      }
      bits.push(slots, go);
    } else {
      const pips = el("div", { class: "pips", "aria-label": "Every step" });
      for (const clip of reviewClips(v)) {
        const st = shortStatus(v, clip, skips);
        const b = btn(clip.cid, { "aria-current": clip.cid === current ? "true" : "false", title: `${clip.cid}: ${st.tag}` }, () => goShort(clip.cid));
        b.prepend(circle(st.done ? "ok" : st.state === "needs" ? "warn" : "open"));
        pips.append(b);
      }
      for (const step of streamSteps(v)) {
        const b = btn(step.id === "captions" ? "Corrections" : step.name.replace(" comment", ""), { title: `${step.name}: ${step.tag}` }, goHub);
        b.prepend(circle(step.done ? "ok" : step.tone === "need" ? "warn" : "open"));
        pips.append(b);
      }
      const refuse = el("div", { class: "refuse" });
      if (job) refuse.append(jobLine(job));
      else if (problems.length) {
        if (last && last.kind === "publish" && last.state === "done" && !last.done) refuse.append(el("b", {}, `Refused at ${clock(last.finished_at ?? last.at)}`), " · ");
        refuse.append(capital(problems.join("; ")));
      }
      refuse.title = refuse.textContent ?? "";
      bits.push(pips, refuse, pub);
    }
    return el("div", { class: "ftwrap" }, el("div", { class: "ft panel", role: "group", "aria-label": "Publish" }, ...bits));
  };

  // ── L3: the hub ─────────────────────────────────────────────────────────────────────────────

  const shortRow = (v: StreamView, clip: Clip): HTMLElement => {
    const skips = skippedOf(v.packet.video);
    const st = shortStatus(v, clip, skips);
    const mine = v.decisions.clips[clip.cid];
    const title = mine?.title ?? clip.titles[0] ?? "";
    const tagTone = st.state === "approved" || st.state === "uploaded" ? "grn" : st.state === "needs" ? "amb" : "gry";
    // A thumbnail is the stills sheet: a plain URL on the Streams site, kept across draws. Over the Admin Center's
    // bridge it would cost a dozen parts a row before anything is pressed, so there the box shows the clip id.
    let thumb: HTMLElement = el("span", { class: "th ph", "aria-hidden": "true" }, clip.cid);
    if (adapter.surface === "streams" && clip.stills && !v.media_deleted && v.media[clip.cid]?.stills) {
      const key = `${v.packet.video}/${clip.cid}/${clip.stills.sha256}`;
      let held = thumbs.get(key);
      if (!held) {
        const img = el("img", { class: "th", alt: "", loading: "lazy" });
        thumbs.set(key, (held = img));
        adapter.media(v.packet.video, clip.cid, "stills", clip.stills.sha256).then((url) => (img.src = url), () => thumbs.delete(key));
      }
      thumb = held;
    }
    const sub =
      st.state === "approved" ? `${Math.round(clip.length_s)} s · ${st.line}` : st.state === "open" ? clipFacts(clip) : st.line;
    const text = el(
      "div",
      { class: "txt" },
      el("div", { class: "nm" }, el("span", { class: "one", title: clipName(clip) }, clipName(clip)), tagFor(st.tag, tagTone)),
      el("div", { class: "ti one", title }, st.state === "open" && !mine?.title ? st.line : title),
      el("div", { class: "su one", title: sub }, sub),
    );
    const act = el("div", { class: "act" });
    if (st.state === "uploaded") {
      const link = clip.youtube_id ? studioLink(clip.youtube_id) : null;
      if (link) act.append(btn("Open in Studio", { class: "sb open" }, () => adapter.open(link), chev()));
    } else if (st.state === "approved" || st.state === "skipped" || st.state === "plain") act.append(btn("Open", { class: "sb open", "aria-label": `Open ${clip.cid}` }, () => goShort(clip.cid), chev()));
    else if (st.low) act.append(btn(`Fix row ${st.low.row}`, { class: "sb p", "aria-label": `Fix row ${st.low.row} of ${clip.cid}` }, () => goShort(clip.cid), chev()));
    else act.append(btn("Review", { class: "sb", "aria-label": `Review ${clip.cid}` }, () => goShort(clip.cid), chev()));
    return el("div", { class: `cr${st.state === "needs" ? " need" : ""}${st.done ? " done" : ""}` }, circle(st.done ? "ok" : st.state === "needs" ? "warn" : "open"), thumb, text, act);
  };

  const stepPane = (v: StreamView, step: Step): HTMLElement | null => {
    if (openStep !== step.id || step.auto) return null;
    const p = v.packet;
    const d = v.decisions;
    if (step.id === "chapters" || step.id === "comment") {
      const current = step.id === "chapters" ? d.chapters.text || p.chapters.text || "" : d.comment.text || p.takeaways.text || "";
      const area = el("textarea", { class: "ed", "aria-label": step.id === "chapters" ? "Chapters text" : "Takeaways comment text", spellcheck: "true" });
      // The default as well as the value, so typing() reads an untouched pane as clean and a poll may redraw it.
      area.defaultValue = current;
      area.value = current;
      const approved = step.id === "chapters" ? d.chapters.approved : d.comment.approved;
      const apply = (approve: boolean): void => {
        const text = area.value;
        const choice: Choice = step.id === "chapters" ? { chapters: { approved: approve, text } } : { comment: { approved: approve, text } };
        openStep = approve ? null : openStep;
        save(choice);
      };
      return el(
        "div",
        { class: "xpane" },
        area,
        el(
          "div",
          { class: "row" },
          approved ? btn("Take approval back", { class: "sb" }, () => apply(false)) : null,
          btn(approved ? "Save text" : "Approve", { class: "sb p" }, () => apply(true)),
        ),
      );
    }
    if (step.id === "captions") {
      const items = p.corrections.changes.map((change) => el("li", {}, `${change.start}  ${change.before} → ${change.after}`));
      return el(
        "div",
        { class: "xpane" },
        el("ul", { class: "changes" }, ...items),
        el("div", { class: "row" }, btn(d.captions.approved ? "Take approval back" : "Approve", { class: d.captions.approved ? "sb" : "sb p" }, () => save({ captions: { approved: !d.captions.approved } }))),
      );
    }
    return null;
  };

  const stepRow = (v: StreamView, step: Step): HTMLElement => {
    const tone = step.tone === "need" ? "amb" : step.done ? "grn" : "gry";
    const text = el(
      "div",
      { class: "txt" },
      el("div", { class: "nm" }, el("span", { class: "one" }, step.name), tagFor(step.tag, tone)),
      el("div", { class: "ti one", title: step.line }, step.line),
      el("div", { class: "su one", title: step.sub }, step.sub),
    );
    const act = el("div", { class: "act" });
    if (step.id === "host") {
      const seg = el("div", { class: `seg${step.tone === "need" ? " ask" : ""}`, role: "group", "aria-label": "Host" });
      for (const host of ["reid", "steve"] as const)
        seg.append(btn(HOST_NAMES[host], { "aria-pressed": v.decisions.host === host ? "true" : "false" }, () => save({ host })));
      act.append(seg);
    } else if (!step.auto) {
      const label = step.done ? "Open" : "Read";
      act.append(btn(label, { class: step.done ? "sb open" : "sb", "aria-expanded": openStep === step.id ? "true" : "false", "aria-label": `${label} ${step.name}` }, () => {
        openStep = openStep === step.id ? null : step.id;
        draw();
      }, chev()));
    }
    const row = el("div", { class: `cr${step.tone === "need" ? " need" : ""}${step.done ? " done" : ""}` }, circle(step.done ? "ok" : step.tone === "need" ? "warn" : "open"), el("div", { class: "cnt", "aria-hidden": "true" }, step.count), text, act);
    const pane = stepPane(v, step);
    return pane ? el("div", {}, row, pane) : row;
  };

  const replyPanel = (v: StreamView): HTMLElement | null => {
    const last = [...v.jobs].reverse().find((job) => job.reply || job.error || Object.keys(job.clips ?? {}).length);
    const noteText = typeof v.note === "string" ? v.note : v.note?.text ?? null;
    if (!last && !noteText) return null;
    const box = el("section", { class: "reply panel", "aria-label": "The box's reply" });
    if (last) {
      box.append(el("div", { class: "lbl" }, `The box's reply · ${jobLine(last)}`));
      const links = Object.entries(last.clips ?? {}).filter(([, info]) => info.youtube_id);
      if (links.length) {
        const ul = el("ul");
        for (const [id, info] of links) {
          const url = studioLink(info.youtube_id!);
          const when = info.publish_at ? ` · ${streamDay(info.publish_at)} ${clock(info.publish_at)}` : "";
          ul.append(el("li", {}, url ? btn(`${id}: ${info.title ?? info.youtube_id}`, { class: "lk" }, () => adapter.open(url)) : `${id}`, when));
        }
        box.append(ul);
      }
      const text = last.reply ?? last.error;
      if (text) box.append(el("pre", {}, text));
    }
    if (noteText) box.append(el("div", { class: "mu" }, noteText));
    return box;
  };

  const drawHub = (v: StreamView): HTMLElement[] => {
    const skips = skippedOf(v.packet.video);
    const p = v.packet;
    const target = firstTarget(v, skips);
    const { done, total } = progress(v, skips);
    const copy = deps.exit || adapter.surface === "streams" ? adapter.streamsLink(p.video) : null;
    const right = el("div", { class: "right" });
    if (copy && p.channel === "ae")
      right.append(btn("Copy link for Steve", { class: "sb q sm" }, () => {
        void adapter.copy(copy).then((ok) => {
          say(ok ? "Link copied." : `Copy failed; the link is ${copy}`, ok ? "ok" : "err");
          draw();
        });
      }));
    const crumb = el("nav", { class: "crumb", "aria-label": "Breadcrumb" }, backButton(parent, leaveHub), el("div", { class: "trail" }, ...crumbTrail(null)), right);
    const head = el(
      "div",
      { class: "sh panel" },
      tagFor(p.channel.toUpperCase(), p.channel),
      el("h2", { class: "one", title: p.title }, p.title),
      el("span", { class: "when" }, `${streamDay(p.made_at)} · ${reviewClips(v).length} Shorts`),
    );
    const hubh = el(
      "div",
      { class: "hubh" },
      el("span", { class: "count" }, `${done} of ${total} done`),
      el("span", { class: "meter", role: "progressbar", "aria-valuemin": "0", "aria-valuemax": String(total), "aria-valuenow": String(done), "aria-label": "Steps done" }, el("i", { style: `width:${total ? Math.round((done / total) * 100) : 0}%` })),
      el(
        "div",
        { class: "nx" },
        el("span", { class: "one" }, nextUpLine(v, target)),
        target ? btn(`Continue at ${target}`, { class: "sb p" }, () => goShort(target), chev()) : null,
      ),
    );
    const shorts = el("div", { class: "ckl" }, el("div", { class: "lbl" }, `Shorts · ${reviewClips(v).length}`), ...reviewClips(v).map((clip) => shortRow(v, clip)));
    const steps = streamSteps(v);
    const extras = el("div", { class: "ckl" }, el("div", { class: "lbl" }, `The full stream · ${steps.length}`), ...steps.map((step) => stepRow(v, step)));
    const others = p.not_shown.length
      ? el("div", { class: "hubf" }, el("span", { class: "lk" }, `Other cuts · ${p.not_shown.length}`), el("span", { class: "two", title: p.not_shown.map((x) => `${x.cid}: ${x.reason}`).join("\n") }, otherCutsLine(p.not_shown)))
      : null;
    const hub = el("section", { class: "hub panel", "aria-label": "Checklist" }, hubh, el("div", { class: "cols" }, shorts, extras), others);
    return [crumb, head, message() ?? el("span", { hidden: true }), hub, replyPanel(v) ?? el("span", { hidden: true }), footer(null)];
  };

  // ── the stream list (Streams site) ─────────────────────────────────────────────────────────

  const drawList = (): HTMLElement[] => {
    const headline = el("div", { class: "sh panel" }, el("h2", {}, "Shorts to review"));
    if (off) return [headline, el("div", { class: "empty panel" }, "Shorts review is not turned on yet.")];
    if (error && !list) return [headline, el("div", { class: "msgline err", role: "alert" }, error)];
    if (!list) return [headline, el("div", { class: "empty panel", role: "status" }, "Loading the streams…")];
    if (!list.length) return [headline, el("div", { class: "empty panel" }, "No stream has Shorts to review right now.")];
    const rows = list.map((row) => {
      const state = row.state === "reviewing" ? `${row.approved} of ${row.clips} approved` : row.state;
      return el(
        "div",
        { class: "cr" },
        el("div", { class: "txt" }, el("div", { class: "nm" }, tagFor(row.channel.toUpperCase(), row.channel), el("span", { class: "one", title: row.title }, row.title)), el("div", { class: "su one" }, `${streamDay(row.made_at)} · ${row.clips} Shorts · ${state}`)),
        el("div", { class: "act" }, btn("Review Shorts", { class: "sb p", "aria-label": `Review Shorts of ${row.title}` }, () => void open(row.video, { deep: true }), chev())),
      );
    });
    return [headline, el("div", { class: "list" }, ...rows)];
  };

  // ── draw and moves ─────────────────────────────────────────────────────────────────────────

  const ctx = (): Ctx => ({
    view: view!,
    adapter,
    skipped: skippedOf(view!.packet.video),
    busy,
    save,
    fix: doFix,
    skip: (id) => {
      skippedOf(view!.packet.video).add(id);
      draw();
    },
    goShort,
    goHub,
    footer,
    canPublish: !publishProblems(view!, startDate, now()).length && !openJob(view!) && !busy,
    publish: doPublish,
    crumbTrail,
    backButton,
    message,
  });

  let drawnScreen = "";

  function draw(): void {
    if (stopped) return;
    const focusKey = (document.activeElement as HTMLElement | null)?.getAttribute?.("aria-label") ?? null;
    const screen = `${level}/${video ?? ""}/${level === "short" ? (cid ?? "") : ""}`;
    const opened = screen === drawnScreen ? [...root.querySelectorAll("details[open] > summary")].map((node) => node.textContent ?? "") : [];
    drawnScreen = screen;
    let nodes: HTMLElement[];
    if (level === "list") nodes = drawList();
    else if (off) nodes = [el("div", { class: "crumb" }, backButton(parent, leaveHub)), el("div", { class: "empty panel" }, "Shorts review is not turned on here yet.")];
    else if (!view) nodes = [el("div", { class: "crumb" }, backButton(parent, leaveHub)), error ? el("div", { class: "msgline err", role: "alert" }, error) : el("div", { class: "empty panel", role: "status" }, "Loading the Shorts…")];
    else if (level === "short" && cid && reviewClips(view).some((clip) => clip.cid === cid)) nodes = drawShort(ctx(), cid);
    else nodes = drawHub(view);
    root.replaceChildren(...nodes);
    if (opened.length) for (const node of root.querySelectorAll<HTMLDetailsElement>("details")) if (opened.includes(node.querySelector(":scope > summary")?.textContent ?? "")) node.open = true;
    if (focusKey) root.querySelector<HTMLElement>(`[aria-label="${CSS.escape(focusKey)}"]`)?.focus({ preventScroll: true });
  }

  function goShort(next: string): void {
    level = "short";
    cid = next;
    note = null;
    draw();
    root.scrollIntoView?.({ block: "start" });
    root.querySelector<HTMLElement>(".crumb button")?.focus({ preventScroll: true });
  }

  function goHub(): void {
    level = "hub";
    cid = null;
    draw();
    root.scrollIntoView?.({ block: "start" });
    root.querySelector<HTMLElement>(".crumb button")?.focus({ preventScroll: true });
  }

  async function open(next: string, at: { deep?: boolean; cid?: string } = {}): Promise<void> {
    if (video !== next) {
      view = null;
      error = null;
      startDate = null;
      openStep = null;
    }
    video = next;
    level = "hub";
    cid = null;
    note = null;
    off = false;
    draw();
    await reload(true);
    if (!view) return;
    const target = at.cid ?? (at.deep ? firstTarget(view, skippedOf(next)) : null);
    if (target) goShort(target);
  }

  async function openList(): Promise<void> {
    level = "list";
    video = null;
    view = null;
    if (pollTimer) clearTimeout(pollTimer);
    draw();
    try {
      const answer = await adapter.list();
      off = isOff(answer);
      list = isOff(answer) ? [] : answer.streams.filter((row) => adapter.surface !== "streams" || row.channel === "ae");
      error = null;
    } catch (failure) {
      error = adapter.describe(failure);
    }
    draw();
  }

  const onKey = (event: KeyboardEvent): void => {
    if (event.key !== "Escape" || event.defaultPrevented || !visible()) return;
    const target = event.target as HTMLElement | null;
    if (target && /^(INPUT|TEXTAREA|SELECT)$/.test(target.tagName) && datePop === false) {
      target.blur();
      return;
    }
    if (datePop) {
      datePop = false;
      draw();
    } else if (level === "short") goHub();
    else if (level === "hub") leaveHub();
    else return;
    event.preventDefault();
  };
  document.addEventListener("keydown", onKey);

  return {
    root,
    open,
    openList,
    level: () => level,
    stop: () => {
      stopped = true;
      if (pollTimer) clearTimeout(pollTimer);
      document.removeEventListener("keydown", onKey);
    },
  };
}

function capital(text: string): string {
  return text ? text[0]!.toUpperCase() + text.slice(1) : text;
}

function shortDay(iso: string): string {
  const [y, m, d] = iso.split("-").map(Number) as [number, number, number];
  return new Date(Date.UTC(y, m - 1, d)).toLocaleDateString("en-US", { month: "short", day: "numeric", timeZone: "UTC" });
}

function chevDown(): SVGElement {
  const icon = chevronIcon();
  icon.classList.add("chevd");
  return icon;
}

/** "1 more drawn, 1 plain, 4 held for a hand storyboard", from the not-shown reasons, else the cids. */
function otherCutsLine(rows: { cid: string; reason: string }[]): string {
  return rows.map((row) => `${row.cid}: ${row.reason}`).join(" · ");
}
