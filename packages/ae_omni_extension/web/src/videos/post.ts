// One blog post to approve (2026-12-31, the owner's vote 2A): the page's picture in its own scroll box beside the
// choices, which stay in view; in a narrow place the choices come first and the page under them. The Admin Center's
// Videos place and the co-host's page draw the same view, each with its own adapter.
//
// Nothing typed or picked is lost to a poll: the choices belong to this view and start again only when the row's own
// answer changed. Every row from the server, a poll's or a save's, lands through take(), so the picture and the
// revision that a press sends always change together. Every word from the server is set as text.

import { type Child, el, focusedControl, restoreFocus } from "../dom";
import { checkIcon, circleCheckIcon, alertTriangleIcon, clockIcon, externalLinkIcon } from "../icons";
import { FileMoved } from "../shortsReview/adapter";
import { chan } from "../social/rail";
import type { VideosAdapter } from "./adapter";
import {
  type AnswerBody,
  approveLabel,
  type Choice,
  choiceOf,
  choiceWhen,
  dayTime,
  madeBy,
  NOBODY,
  pacificInput,
  pagePicture,
  pageUrl,
  runUrl,
  STATE_WORDS,
  toggleCredit,
  type VideoRow,
  WHEN_DAYS,
  whenBody,
  whenProblem,
  whenWords,
  whoAnswered,
} from "./model";

/** Narrower than this, the choices come first and the page's phone picture under them. */
export const TWO_PX = 640;

export interface PostView {
  root: HTMLElement;
  /** Draw *row*, with who can be credited; the same post with nothing new keeps the page as it is. */
  show(row: VideoRow, people: string[]): void;
  slug(): string | null;
  /** The post is closed: an answer still on its way draws nothing here. */
  clear(): void;
  stop(): void;
}

export interface PostOptions {
  adapter: VideosAdapter;
  now?: () => number;
  /** A row as the server holds it now: after an answer, or a 409. */
  onRow(row: VideoRow): void;
}

type Note = { text: string; tone: "err" | "info" } | null;
const CHANGED = "The post changed meanwhile. Check it, then answer again.";

export function createPost({ adapter, now = () => Date.now(), onRow }: PostOptions): PostView {
  let row: VideoRow | null = null;
  let choice: Choice | null = null;
  let people: string[] = [];
  let changing = false;
  /** A choice was made by hand. */
  let made = false;
  /** The revision that was on screen when Skip was asked, or null while it is not. */
  let skipping: number | null = null;
  let busy: "publish" | "skip" | null = null;
  /** Each save's number per post: only the last one's answer counts. */
  const saves = new Map<string, number>();
  /** The newest row that came while an answer was on its way. */
  let later: VideoRow | null = null;
  let note: Note = null;
  let narrow = false;
  let drawnPicture = "";
  /** The drawn picture could not load: the next read of the list tries it once more. */
  let broken = false;
  /** The row that show() was last given: a redraw brings the very same one, only a read brings another. */
  let seen: VideoRow | null = null;

  const page = el("div", { class: "vp-pg", role: "region", "aria-label": "The page", tabindex: "0" });
  const choices = el("section", { class: "vp-ctl", "aria-label": "Your answer" });
  /** Says what somebody else did, for a screen reader. */
  const live = el("p", { class: "ls-live", role: "status", "aria-live": "polite" });
  const root = el("div", { class: "vp-two" }, page, choices, live);

  // ── the page's picture ─────────────────────────────────────────────────────
  function drawPicture(again = false): void {
    if (!row) return;
    const at = row;
    const kind = pagePicture(at, narrow);
    const picture = kind ? at.pictures[kind] : undefined;
    const key = `${at.slug}/${kind}/${picture?.sha256}`;
    if (key === drawnPicture && !again) return;
    drawnPicture = key;
    broken = false;
    page.scrollTop = 0;
    if (!kind || !picture) {
      page.replaceChildren(el("div", { class: "vp-ph" }, el("b", {}, at.title), el("p", {}, "There is no picture of the page yet.")));
      return;
    }
    const words = el("p", {}, "Loading the page picture");
    page.replaceChildren(el("div", { class: "vp-ph is-wait" }, el("b", {}, at.title), words));
    const failed = (): void => {
      if (drawnPicture !== key) return;
      broken = true;
      const retry = el("button", { type: "button", class: "btn btn-quiet" }, "Try again");
      retry.addEventListener("click", () => {
        page.focus({ preventScroll: true });
        drawPicture(true);
      });
      page.replaceChildren(el("div", { class: "vp-ph", role: "status" }, el("b", {}, at.title), el("p", {}, "The page picture could not load."), retry));
    };
    adapter
      .picture(at, kind, (done, total) => {
        if (total > 1) words.textContent = `Loading the page picture, ${Math.round((done / total) * 100)}%`;
      })
      .then((src) => {
        if (drawnPicture !== key) return;
        const img = el("img", { alt: at.title, width: String(picture.w), height: String(picture.h) });
        img.addEventListener("load", () => {
          if (drawnPicture === key) page.replaceChildren(img);
        });
        img.addEventListener("error", () => {
          adapter.drop?.(at, kind);
          failed();
        });
        img.src = src;
      })
      .catch(async (error: unknown) => {
        // The server has another picture by now: read the post again, so the new one comes with its revision.
        const next = error instanceof FileMoved ? await adapter.read(at.slug).catch(() => null) : null;
        if (drawnPicture !== key) return;
        if (next) {
          onRow(next);
          apply(next);
        }
        failed(); // nothing, when a new picture is on its way
      });
  }

  // ── sending ────────────────────────────────────────────────────────────────
  /** *rev* is the revision that the pressed button was drawn with. */
  async function send(answer: "publish" | "skip", rev: number): Promise<void> {
    if (!row || !choice || busy) return;
    const at = row;
    const problem = answer === "publish" ? whenProblem(choice, now()) : null;
    if (problem) {
      note = { text: problem, tone: "err" };
      changing = true;
      draw();
      choices.querySelector<HTMLElement>('[data-focus-key="at"]')?.focus();
      return;
    }
    const mine = (saves.get(at.slug) ?? 0) + 1;
    saves.set(at.slug, mine);
    const body: AnswerBody = {
      rev,
      answer,
      credits: choice.credits,
      ai_voice: choice.ai,
      when: answer === "publish" ? whenBody(choice) : "video",
      ...(answer === "skip" ? { confirm: true as const } : {}),
    };
    busy = answer;
    note = null;
    draw();
    let next: VideoRow | null = null;
    let said: Note = null;
    try {
      next = await adapter.answer(at.slug, body);
    } catch (error) {
      if (adapter.status(error) === 409) {
        next = adapter.conflict(error) ?? (await adapter.read(at.slug).catch(() => null));
        said = next?.answer && next.answer.state !== "failed" ? { text: `${next.answer.by_name} was first.`, tone: "info" } : { text: CHANGED, tone: "err" };
      } else {
        said = { text: `Could not save the answer: ${adapter.describe(error)}`, tone: "err" };
        // No answer to the save does not mean it was not saved: read what the server holds.
        next = await adapter.read(at.slug).catch(() => null);
        if (next?.answer && next.answer.id !== at.answer?.id) said = null;
      }
    }
    if (saves.get(at.slug) !== mine) return; // answered again since: the last save tells
    if (next) onRow(next);
    if (row?.slug !== at.slug) return;
    const waited = !!busy;
    busy = null;
    if (next) take(next);
    if (later) take(later);
    later = null;
    note = said;
    // Not saved, and not the draft that was looked at either.
    if (said?.tone === "err" && said.text !== CHANGED && row.waiting && row.rev !== at.rev) note = { text: `${said.text.replace(/\.$/, "")}. ${CHANGED}`, tone: "err" };
    if (row.answer && row.answer.state !== "failed") {
      skipping = null;
      changing = false;
    }
    drawPicture();
    draw();
    // The button that was pressed is gone or changed: the outcome takes the focus.
    if (waited) focusHeading();
  }
  const focusHeading = (): void => choices.querySelector<HTMLElement>(".vp-h b")?.focus({ preventScroll: true });

  // ── the choices ────────────────────────────────────────────────────────────
  function press(node: HTMLElement, key: string, act: () => void): void {
    node.dataset.focusKey = key;
    node.addEventListener("click", () => {
      if (busy) return;
      note = null;
      act();
    });
  }

  function whoNode(at: Choice): HTMLElement {
    const group = el("div", { class: "vp-who", role: "group", "aria-label": "Who made it, one or both" });
    // A name shows as its first word; the answer carries it whole.
    for (const [id, label, on] of [...people.map((name) => [name, name.split(" ")[0]!, at.credits.includes(name)] as const), ["ai", "AI voice", at.ai] as const]) {
      const b = el("button", { type: "button", "aria-pressed": String(on), disabled: !!busy }, label);
      press(b, `who:${id}`, () => {
        if (choice) choice = toggleCredit(choice, id, people);
        made = true;
        draw();
      });
      group.append(b);
    }
    return el(
      "div",
      { class: "vp-fl" },
      el("span", { class: "vp-l" }, "Who made it, one or both"),
      group,
      at.credits.length ? null : el("p", { class: "vp-nt" }, at.ai ? `The post will name ${NOBODY}, with an AI voice.` : `With nobody picked, the post will name ${NOBODY}.`),
    );
  }

  function whenNode(at: Choice, of: VideoRow, approve: HTMLElement): HTMLElement {
    const words = choiceWhen(at, of, now());
    const change = el("button", { type: "button", class: "vp-lnk", "aria-expanded": String(changing), disabled: !!busy, "aria-label": changing ? undefined : "Change when it goes out" }, changing ? "Close" : "Change");
    press(change, "change", () => {
      changing = !changing;
      draw();
    });
    const lead = el("span", {});
    const line = el("div", { class: "vp-when" }, clockIcon(), lead, change);
    const say = (next: { lead: string; time: string }) => lead.replaceChildren(next.lead, ...(next.time ? [el("b", {}, next.time)] : []));
    say(words);
    const node = el("div", { class: "vp-fl" }, el("span", { class: "vp-l" }, "Goes out"), line);
    if (!changing) return node;
    const list = el("div", { class: "vp-pick", role: "radiogroup", "aria-label": "Goes out" });
    const video = whenWords("video", of, now());
    for (const [id, label] of [["video", `${video.lead}${video.time}`], ["now", "Now, as soon as the page is ready"], ["at", "On a day and time you pick"]] as const) {
      const input = el("input", { type: "radio", name: "vp-when", value: id, checked: at.when === id, disabled: !!busy, "data-focus-key": `when:${id}` });
      input.addEventListener("change", () => {
        note = null;
        if (choice) choice = { ...choice, when: id };
        made = true;
        draw();
      });
      list.append(el("label", {}, input, el("span", {}, label)));
    }
    if (at.when === "at") {
      const field = el("input", {
        type: "datetime-local",
        class: "sv-ed-when",
        "aria-label": "Day and time, Pacific",
        "data-focus-key": "at",
        value: at.at,
        min: pacificInput(now()),
        max: pacificInput(now() + WHEN_DAYS * 86_400_000),
        disabled: !!busy,
      });
      // Typed in place: only the words that follow from it change, so the field keeps the focus.
      field.addEventListener("input", () => {
        choice = { ...(choice ?? at), at: field.value };
        made = true;
        say(choiceWhen(choice, of, now()));
        approve.lastChild!.textContent = approveLabel(choice, of, now());
      });
      list.append(el("div", { class: "vp-at" }, field, el("span", { class: "vp-nt" }, "Pacific time")));
    }
    node.append(list);
    return node;
  }

  function askSkip(asked: number): HTMLElement {
    const yes = el("button", { type: "button", class: "btn btn-danger", disabled: !!busy }, busy === "skip" ? "Skipping" : "Skip and delete the draft");
    press(yes, "skip-yes", () => void send("skip", asked));
    const no = el("button", { type: "button", class: "btn btn-quiet", disabled: !!busy }, "Keep it");
    press(no, "skip-no", () => {
      skipping = null;
      draw();
      choices.querySelector<HTMLElement>('[data-focus-key="skip"]')?.focus();
    });
    return el("div", { class: "vp-ask", role: "group", "aria-label": "Skip this post?" }, el("p", {}, el("b", {}, "Skip this post?"), " Its draft page is deleted from the website, and the post is not suggested again."), el("div", { class: "vp-acts" }, yes, no));
  }

  function form(of: VideoRow, at: Choice): Child[] {
    const approve = el("button", { type: "button", class: "btn btn-primary vp-go", disabled: !!busy }, checkIcon(), el("span", {}, busy === "publish" ? "Sending" : approveLabel(at, of, now())));
    press(approve, "approve", () => void send("publish", of.rev));
    const skip = el("button", { type: "button", class: "btn btn-quiet", disabled: !!busy }, "Skip");
    press(skip, "skip", () => {
      skipping = of.rev;
      draw();
      choices.querySelector<HTMLElement>('[data-focus-key="skip-no"]')?.focus();
    });
    return [whoNode(at), whenNode(at, of, approve), approve, skipping !== null ? askSkip(skipping) : skip];
  }

  /** A link the page opens its own safe way: the Admin Center hands it to the host (openLink.ts openPlainLinks). */
  const link = (href: string, words: string, place: string): HTMLElement => el("a", { class: "vp-lnk", href, target: "_blank", rel: "noopener noreferrer", "data-place": place }, externalLinkIcon(), words);

  function answered(of: VideoRow): HTMLElement | null {
    const a = of.answer;
    if (!a) return null;
    const when = whenWords(a.when, of, now());
    const at = Date.parse(a.at);
    const run = runUrl(a.run_url);
    const published = a.answer === "publish";
    // Once it is out, "at once" would read as if it still had to go.
    const goes = a.state === "done" && of.publish_at && Date.parse(of.publish_at) <= now() ? dayTime(Date.parse(of.publish_at)) : `${when.lead}${when.time}`;
    return el(
      "div",
      { class: "vp-ans" },
      el("p", { class: `vp-state is-${a.state}` }, a.state === "failed" ? alertTriangleIcon() : a.state === "done" ? circleCheckIcon(16) : clockIcon(), el("b", {}, STATE_WORDS[a.state])),
      el("p", {}, el("b", {}, whoAnswered(a)), Number.isNaN(at) ? null : `, ${dayTime(at)}`),
      el(
        "dl",
        {},
        ...(published
          ? [el("dt", {}, "Goes out"), el("dd", {}, goes), el("dt", {}, "Made by"), el("dd", {}, madeBy(a.credits, a.ai_voice))]
          : [el("dt", {}, "Draft page"), el("dd", {}, a.state === "done" ? "Deleted" : a.state === "failed" ? "Still there" : "Being deleted")]),
      ),
      a.note ? el("p", { class: "vp-why" }, a.note) : null,
      run ? link(run, "Open the run", "the run") : null,
    );
  }

  function draw(): void {
    if (!row || !choice) return;
    const of = row;
    const mark = focusedControl(choices);
    const hold = of.status === "draft" && !!of.hold;
    const url = pageUrl(of.page_url);
    const said = note ? el("p", { class: `vp-note is-${note.tone}`, role: note.tone === "err" ? "alert" : "status" }, note.text) : null;
    const children: Child[] = [
      el("div", { class: "vp-h" }, chan(of.channel === "ae" || of.channel === "hc" ? of.channel : null), el("b", { tabindex: "-1" }, of.waiting ? "Blog post to approve" : hold ? "Blog post on hold" : "Blog post")),
      answered(of),
      hold ? el("p", { class: "vp-hold", role: "status" }, el("b", {}, "This post cannot be approved yet."), of.hold === "no_picture" ? " There is no picture of its page. The picture is tried again every hour, and the choices show here when it is in." : " The website is not ready with its page.") : null,
      ...(of.waiting ? form(of, choice) : []),
      said,
      !of.waiting && !hold && !of.answer ? el("p", { class: "vp-nt" }, of.status === "skipped" ? "This post was skipped." : of.status === "live" ? "This post is approved on the website." : "This draft is not one to approve here.") : null,
      url ? link(url, "Open the full page", "the website") : null,
      of.waiting ? el("p", { class: "vp-nt" }, `You or ${adapter.other} can answer. The first answer counts.`) : null,
    ];
    choices.replaceChildren(...children.filter((child): child is Node | string => !!child));
    restoreFocus(choices, mark);
  }

  /** *next* is the row now, unless a newer one is; the choices start again only when its answer did. */
  function take(next: VideoRow): boolean {
    const old = row;
    const same = !!old && old.slug === next.slug;
    if (same && (next.rev < old.rev || (old.rev === next.rev && JSON.stringify(old) === JSON.stringify(next)))) return false;
    row = next;
    const again = !same || !choice || old.answer?.id !== next.answer?.id || old.answer?.state !== next.answer?.state || (!made && old.rev !== next.rev);
    if (!same) {
      changing = false;
      note = later = busy = skipping = null;
      live.textContent = "";
    } else if (old.rev !== next.rev) {
      if (next.waiting && (made || skipping !== null)) note = { text: CHANGED, tone: "info" };
      else if (again) note = null;
      skipping = null;
    }
    if (again) {
      choice = choiceOf(next, now());
      made = false;
    }
    return true;
  }

  /** *next* from a read; true when it was drawn. */
  function apply(next: VideoRow): boolean {
    const old = row?.slug === next.slug ? row : null;
    if (busy && old) {
      // An answer on its way draws the row itself.
      if (!later || next.rev > later.rev) later = next;
      return false;
    }
    const held = focusedControl(choices);
    const read = seen !== next;
    seen = next;
    if (!take(next)) {
      // The box names a picture before it sends it: the same row can have it by now. Not under a pressed "Try again".
      const at = document.activeElement;
      if (read && broken && row?.slug === next.slug && (at === page || !page.contains(at))) drawPicture(true);
      return false;
    }
    size();
    drawPicture();
    draw();
    if (!old) return true;
    if (next.answer && next.answer.id !== old.answer?.id) live.textContent = `${whoAnswered(next.answer)}. ${STATE_WORDS[next.answer.state]}.`;
    if (held && !choices.contains(document.activeElement)) focusHeading(); // the focused control went away
    return true;
  }

  let observer: ResizeObserver | null = null;
  const size = (): void => {
    if (!root.clientWidth) return; // hidden: keep the last layout
    const next = root.clientWidth < TWO_PX;
    root.dataset.width = next ? "one" : "two";
    if (next === narrow) return;
    narrow = next;
    // Read in the order it stands on the page.
    if (narrow) root.append(page);
    else root.prepend(page);
    drawPicture();
  };
  if (typeof ResizeObserver !== "undefined") {
    observer = new ResizeObserver(size);
    observer.observe(root);
  }

  return {
    root,
    slug: () => row?.slug ?? null,
    show: (next, names) => {
      // A name the row credits stays pickable when the server's list lacks it.
      const all = [...new Set([...names, ...next.credits, ...(next.answer?.credits ?? [])])];
      const renamed = all.join() !== people.join();
      people = all;
      if (!apply(next) && renamed && !busy) draw();
    },
    clear: () => {
      row = later = null;
      busy = null;
      drawnPicture = "";
    },
    stop: () => {
      row = later = null;
      drawnPicture = "";
      observer?.disconnect();
    },
  };
}
