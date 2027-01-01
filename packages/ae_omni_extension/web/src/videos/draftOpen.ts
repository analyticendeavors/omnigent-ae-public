// One open draft under its row in To do (2026-12-31, the owner's votes 1A, 2B and 3A). It is made once and stays in the
// page while the rest is drawn again around it, so the cursor and the typed text stay where they are.

import { type Child, el } from "../dom";
import { checkIcon, chevronDownIcon, chevronRightIcon, closeIcon, plusIcon, videoCheckIcon } from "../icons";
import { chapterProblems, commentProblem, type DraftContent, editOf, failedWords, freshEdit, type Part, type PartDraft, type RowEdit, secondsOf } from "./drafts";

export interface OpenDraftState {
  title: string;
  has: PartDraft;
  /** A save runs on this video; *mine* is what this draft's own one does. */
  busy: boolean;
  mine: "publish" | "skip" | null;
  note: { text: string; tone: "err" | "info" } | null;
}
export interface OpenDraft {
  video: string;
  part: Part;
  root: HTMLElement;
  update(state: OpenDraftState): void;
}
export interface OpenDraftOptions {
  video: string;
  part: Part;
  state: OpenDraftState;
  send(answer: "publish" | "skip", content?: DraftContent): void;
  close(): void;
}

const HEAD: Partial<Record<Part, [title: string, sub: string]>> = {
  chapters: ["Chapters", "A draft from what you say in the video"],
  captions: ["Corrected captions", "Your words from the recording, with names spelled right"],
};
let ids = 0;

export function createOpenDraft({ video, part, state: first, send, close }: OpenDraftOptions): OpenDraft {
  let state = first;
  let edit = editOf(video, part, first.has);
  /** He pressed the button once: from then on what is wrong is said as he types. */
  let tried = false;
  const id = `vd-${++ids}`;

  const button = (key: string, cls: string, press: () => void, ...children: Child[]): HTMLButtonElement => {
    const b = el("button", { type: "button", class: cls, "data-focus-key": key }, ...children);
    b.addEventListener("click", press);
    return b;
  };
  // An answer to a newer draft is only his when he wrote the words himself: he has not read that one.
  const stale = (): boolean => edit.from.sha256 !== state.has.draft?.sha256;
  const mayPublish = (): boolean => !state.busy && (!stale() || (edit.typed && part !== "captions"));
  const maySkip = (): boolean => !state.busy && !stale();

  const title = el("b", { id: `${id}-t` });
  const failed = el("p", { class: "vp-note is-err" });
  const note = el("p", { class: "vp-note" });
  const newerWords = el("span", { id: `${id}-n` });
  const newer = el("div", { class: "vd-new", role: "status" }, newerWords, button(`take:${part}`, "vp-lnk", take, "Take the newer one"));
  const content = el("div", { class: "vd-c" });
  const wrong = el("p", { class: "vd-err", role: "alert", id: `${id}-w` });
  const go = button(`send:${part}`, "btn btn-primary vc-b", publish);
  const skip = button(`skip:${part}`, "btn btn-quiet vc-b", () => {
    if (maySkip()) send("skip");
  });
  const shut = button(`read:${part}`, "vd-x", close, chevronDownIcon(18));
  shut.setAttribute("aria-expanded", "true");
  const head = HEAD[part];
  const root = el(
    "li",
    { class: "vc-td vd-op", "aria-labelledby": `${id}-t` },
    el("div", { class: "vd-h" }, el("span", { class: "vc-ic" }, videoCheckIcon(part)), el("div", {}, title, head ? el("p", {}, head[1]) : null), shut),
    failed,
    newer,
    content,
    wrong,
    note,
    el("div", { class: "vd-acts" }, go, skip),
  );

  // ── chapters ──
  interface RowNodes {
    root: HTMLElement;
    time: HTMLInputElement;
    title: HTMLTextAreaElement;
    remove: HTMLElement;
    err: HTMLElement;
  }
  const nodes = new Map<RowEdit, RowNodes>();
  const list = el("ul", { class: "vd-cr" });
  const typed = (): void => {
    edit.typed = true;
    if (tried) check();
    update(state); // typing his own words can make the button work
  };
  function rowNode(row: RowEdit): HTMLElement {
    const time = el("input", { type: "text", class: "vd-in", autocomplete: "off", spellcheck: "false" });
    time.value = row.time;
    time.addEventListener("input", () => {
      row.time = time.value;
      typed();
    });
    // A box that grows, so a long title wraps on a phone. It stays one line of text: Enter does nothing.
    const name = el("textarea", { class: "vd-in", rows: "1" });
    name.value = row.title;
    name.addEventListener("keydown", (event) => {
      if (event.key === "Enter" && !event.isComposing) event.preventDefault();
    });
    name.addEventListener("input", () => {
      if (/[\r\n]/.test(name.value)) name.value = name.value.replace(/[\r\n]+/g, " ");
      row.title = name.value;
      typed();
    });
    const remove = button("", "vd-x", () => {
      if (state.busy) return;
      const at = edit.rows.indexOf(row);
      edit.rows.splice(at, 1);
      nodes.delete(row);
      li.remove();
      number();
      typed();
      const next = edit.rows[at] ?? edit.rows[at - 1];
      (next ? nodes.get(next)!.remove : add).focus({ preventScroll: true });
    }, closeIcon());
    const err = el("p", { class: "vd-err", id: `${id}-r${++ids}`, hidden: true });
    const li = el("li", {}, time, name, remove, err);
    // A new one goes to its place by its time, once he is done with it.
    li.addEventListener("focusout", (event) => {
      const start = secondsOf(row.time);
      if (!row.added || start === null || li.contains(event.relatedTarget as Node | null)) return;
      row.added = false;
      const others = edit.rows.filter((one) => one !== row);
      const after = others.findIndex((one) => (secondsOf(one.time) ?? -1) > start);
      if (after < 0) return;
      others.splice(after, 0, row);
      edit.rows = others;
      nodes.get(others[after + 1]!)!.root.before(li);
      number();
      if (tried) check();
    });
    nodes.set(row, { root: li, time, title: name, remove, err });
    return li;
  }
  function number(): void {
    edit.rows.forEach((row, i) => {
      const at = nodes.get(row)!;
      at.time.setAttribute("aria-label", `Time of chapter ${i + 1}`);
      at.title.setAttribute("aria-label", `Title of chapter ${i + 1}`);
      at.remove.setAttribute("aria-label", `Remove chapter ${i + 1}`);
    });
  }
  const add = button(`add:${part}`, "vp-lnk", () => {
    if (state.busy) return;
    const row: RowEdit = { time: "", title: "", added: true };
    edit.rows.push(row);
    list.append(rowNode(row));
    number();
    typed();
    nodes.get(row)!.time.focus();
  }, plusIcon(15), "Add a chapter");

  // ── the comment ──
  const text = el("textarea", { class: "vd-in vd-ta", rows: "6", "aria-label": "First comment" });
  text.addEventListener("input", () => {
    edit.text = text.value;
    typed();
  });

  function fill(): void {
    tried = false;
    wrong.textContent = "";
    if (part === "chapters") {
      nodes.clear();
      list.classList.toggle("is-long", (edit.from.duration_s ?? 0) >= 3600);
      list.replaceChildren(...edit.rows.map(rowNode));
      number();
      content.replaceChildren(list, add);
    } else if (part === "comment") {
      text.value = edit.text;
      content.replaceChildren(text);
    } else {
      const { words = [], lines = 0, more = 0 } = edit.from;
      content.replaceChildren(
        words.length
          ? el("ul", { class: "vd-ws" }, ...words.map(({ before, after, n }) => el("li", {}, el("s", {}, before), chevronRightIcon(15), el("span", { class: "sr-only" }, "becomes"), el("b", {}, after), el("span", {}, n === 1 ? "once" : `${n} times`))))
          : el("p", { class: "vd-same" }, lines ? "The changes could not be listed." : "Nothing to correct. This puts your own transcript on the video instead of the automatic one."),
        ...(more ? [el("p", { class: "vd-same" }, `${more} more ${more === 1 ? "change is" : "changes are"} not listed.`)] : []),
      );
    }
  }

  /** Say what is wrong, each at its row. Gives the box to go to, or null when all is right. */
  function check(): HTMLElement | null {
    if (part === "captions") return null;
    if (part === "comment") {
      const problem = commentProblem(edit.text);
      mark(text, problem ? wrong : null);
      say(wrong, problem);
      return problem ? text : null;
    }
    const problems = chapterProblems(edit.rows, edit.from.duration_s);
    let to: HTMLElement | null = null;
    edit.rows.forEach((row, i) => {
      const at = nodes.get(row)!;
      const own = problems.rows.filter((one) => one.row === i);
      say(at.err, own.map((one) => one.text).join(" ") || null);
      at.err.hidden = !own.length;
      for (const field of ["time", "title"] as const) {
        const bad = own.some((one) => one.field === field);
        mark(at[field], bad ? at.err : null);
        if (bad) to ??= at[field];
      }
    });
    say(wrong, problems.all);
    return to ?? (problems.all ? add : null);
  }
  function mark(box: HTMLElement, by: HTMLElement | null): void {
    if (by) {
      box.setAttribute("aria-invalid", "true");
      box.setAttribute("aria-describedby", by.id);
    } else for (const name of ["aria-invalid", "aria-describedby"]) box.removeAttribute(name);
  }
  /** Set only what is new, so a screen reader hears it once. */
  function say(at: HTMLElement, words: string | null): void {
    if (at.textContent !== (words ?? "")) at.textContent = words ?? "";
  }

  function publish(): void {
    if (!mayPublish()) return;
    tried = true;
    const to = check();
    if (to) return to.focus();
    if (part === "captions") send("publish");
    else send("publish", part === "comment" ? edit.text.trim() : edit.rows.map((row) => ({ start: secondsOf(row.time)!, title: row.title.trim() })));
  }
  function take(): void {
    if (state.busy || !state.has.draft) return;
    edit = freshEdit(video, part, state.has);
    fill();
    update(state);
    shut.focus({ preventScroll: true });
  }

  function update(next: OpenDraftState): void {
    state = next;
    say(title, head?.[0] ?? state.title);
    shut.setAttribute("aria-label", `Close: ${title.textContent}`);
    say(failed, failedWords(state.has));
    say(note, state.note?.text ?? null);
    note.className = `vp-note is-${state.note?.tone ?? "info"}`;
    note.setAttribute("role", state.note?.tone === "err" ? "alert" : "status");
    newer.hidden = !stale();
    say(newerWords, stale() ? `A newer draft came.${edit.typed ? " What you typed is still here." : ""}` : null);
    const label = state.mine === "publish" ? "Saving" : part === "comment" ? "Post the comment" : "Put them on the video";
    if (go.textContent !== label) go.replaceChildren(checkIcon(), label);
    say(skip, state.mine === "skip" ? "Saving" : "Not this one");
    for (const [b, may, mine] of [[go, mayPublish(), "publish"], [skip, maySkip(), "skip"]] as const) {
      b.toggleAttribute("aria-disabled", !may);
      if (!may) b.setAttribute("aria-disabled", "true");
      if (!may && stale()) b.setAttribute("aria-describedby", newerWords.id);
      else b.removeAttribute("aria-describedby");
      b.toggleAttribute("aria-busy", state.mine === mine);
      if (state.mine === mine) b.setAttribute("aria-busy", "true");
    }
    // What is on its way is not changed under it.
    for (const box of content.querySelectorAll<HTMLInputElement | HTMLTextAreaElement>(".vd-in")) box.readOnly = !!state.mine;
  }

  fill();
  update(first);
  return { video, part, root, update };
}
