// The parts of a stream's draft (2026-12-31, votes 1D and 2A): one line each, and an open part with its boxes. It is
// made once for a draft and only its words are changed after that, so a poll takes no cursor and no typed text.

import { type Child, el } from "../dom";
import { checkIcon, closeIcon, plusIcon, videoCheckIcon } from "../icons";
import { BLOG_HOST, type BlogHost, bytesOf, detailsEdit, FIELD_NAME, type FieldKey, fieldsOf, freshDetails, headWords, lineOf, MAX_DESCRIPTION, MAX_TAGS, MAX_TITLE, problemsOf, sameDraft, sendable, type StreamDraft, tagsSize, todayOf, withTags } from "./details";

export interface FormState {
  draft: StreamDraft;
  /** The stream's own day. */
  day: string;
  saving: string | null;
  failed: string | null;
  note: { text: string; tone: "err" | "info" } | null;
  /** "Draft again", or its question. */
  again: HTMLElement | null;
}
export interface DetailsForm {
  video: string;
  root: HTMLElement;
  /** The form still stands for this draft: it is the one he reads, or he typed over the one before it. */
  holds(draft: StreamDraft): boolean;
  /** Gives the line for the head. */
  update(state: FormState): string;
}
export interface DetailsFormOptions {
  video: string;
  draft: StreamDraft;
  now: () => number;
  publish(): void;
  dismiss(): void;
}
let ids = 0;
/** Lines of the description that show before "Show all". */
const FEW_LINES = 8;

export function createDetailsForm({ video, draft: first, now, publish: send, dismiss }: DetailsFormOptions): DetailsForm {
  let edit = detailsEdit(video, first);
  let state: FormState | null = null;
  /** He pressed the button once: from then on what is wrong is said as he types. */
  let tried = false;
  let whole = false;
  let adding = false;
  /** The draft as the parts show it: the one he reads, with a newer one's stream settings, which are the server's to write. */
  let shown = edit.from;
  const id = `sd-${++ids}`;

  const button = (key: string, cls: string, press: () => void, ...children: Child[]): HTMLButtonElement => {
    const b = el("button", { type: "button", class: cls, "data-focus-key": key }, ...children);
    b.addEventListener("click", press);
    return b;
  };
  const say = (at: HTMLElement, words: string): void => {
    if (at.textContent !== words) at.textContent = words;
  };
  const stale = (): boolean => !!state && !sameDraft(edit.from, state.draft);
  // A newer draft may take his own words only when he wrote some: he has not read that one.
  const mayPublish = (): boolean => !state?.saving && (!stale() || edit.typed);
  const mayDismiss = (): boolean => !state?.saving && !stale();
  /** What is on its way to YouTube is not changed under it. */
  const locked = (): boolean => state?.saving === "publish";
  function typed(): void {
    edit.typed = true;
    edit.turn++;
    refresh();
  }

  // ── the parts ──
  interface Part {
    root: HTMLElement;
    icon: HTMLElement;
    line: HTMLElement;
    toggle: HTMLButtonElement;
    content: HTMLElement;
    notes: HTMLElement;
    err: HTMLElement;
    /** Where to go when it is wrong. */
    box: HTMLElement;
  }
  const parts = new Map<FieldKey, Part>();
  const list = el("div", { class: "sd-ps" });
  const changed = el("p", { class: "sd-t", role: "status" });

  const title = el("textarea", { class: "vd-in sd-one", rows: "1", id: `${id}-title`, "aria-label": "Title" });
  title.addEventListener("keydown", (event) => {
    if (event.key === "Enter" && !event.isComposing) event.preventDefault();
  });
  title.addEventListener("input", () => {
    if (/[\r\n\t]/.test(title.value)) title.value = title.value.replace(/[\r\n\t]+/g, " ");
    edit.title = title.value;
    typed();
  });
  const description = el("textarea", { class: "vd-in vd-ta sd-ta", id: `${id}-description`, "aria-label": "Description" });
  description.addEventListener("input", () => {
    edit.description = description.value;
    typed();
  });
  const all = button("sd:all", "vp-lnk", () => {
    whole = !whole;
    refresh();
  });

  const tagList = el("ul", { class: "sd-ch", "aria-label": "Tags" });
  const tagIn = el("input", { type: "text", class: "vd-in", id: `${id}-tag`, autocomplete: "off", placeholder: "Add a tag", "aria-label": "Add a tag" });
  tagIn.addEventListener("input", () => {
    edit.tag = tagIn.value;
    // A comma ends a tag, also in a list that was pasted.
    if (edit.tag.includes(",")) addTags(edit.tag.slice(0, edit.tag.lastIndexOf(",")), edit.tag.slice(edit.tag.lastIndexOf(",") + 1).trimStart());
    else typed();
  });
  tagIn.addEventListener("keydown", (event) => {
    if (event.key !== "Enter" || event.isComposing) return;
    event.preventDefault();
    addTags(tagIn.value, "");
  });
  const addTag = button("sd:tag", "btn btn-quiet vc-b", () => {
    addTags(tagIn.value, "");
    tagIn.focus({ preventScroll: true });
  }, plusIcon(15), "Add");
  function addTags(words: string, rest: string): void {
    if (locked()) return;
    edit.tags = withTags(edit.tags, words);
    tagIn.value = edit.tag = rest;
    typed();
  }

  const picked = el("ul", { class: "sd-ch", "aria-label": "Playlists" });
  const more = el("ul", { class: "sd-ch", id: `${id}-more`, "aria-label": "More playlists" });
  const addList = button("sd:list", "vp-lnk", () => {
    adding = !adding;
    refresh();
  });
  addList.setAttribute("aria-controls", more.id);

  /** One chip for each name. The nodes of names that stay are kept, so the focus is too. */
  function chips(at: HTMLElement, names: string[], kind: "remove" | "add", fixed: string | null, press: (name: string) => void): void {
    const old = new Map([...at.children].map((node) => [(node as HTMLElement).dataset.name, node]));
    [...new Set(names)].forEach((name, i) => {
      let node = old.get(name);
      old.delete(name);
      if (!node) {
        node = el("li", { "data-name": name });
        if (name === fixed) node.append(el("span", { title: "This one always stays" }, name));
        else if (kind === "add") node.append(button("", "sd-c", () => press(name), plusIcon(14), name));
        else {
          const b = button("", "sd-x", () => press(name), closeIcon());
          b.setAttribute("aria-label", `Remove ${name}`);
          node.append(el("span", {}, name), b);
        }
      }
      if (at.children[i] !== node) at.insertBefore(node, at.children[i] ?? null);
    });
    for (const node of old.values()) node.remove();
  }
  /** Take *name* away or put it in, and go on with its neighbour. */
  function change(at: HTMLElement, name: string, next: () => void, instead: HTMLElement): void {
    if (locked()) return;
    const i = [...at.children].findIndex((node) => (node as HTMLElement).dataset.name === name);
    next();
    typed();
    const to = at.hidden ? null : (at.children[i] ?? at.children[i - 1])?.querySelector<HTMLElement>("button");
    (to ?? instead).focus({ preventScroll: true });
  }

  const settings = el("ul", { class: "sd-st" });
  const date = el("input", { type: "date", class: "vd-in sd-date", id: `${id}-date`, "aria-label": "Day of the blog announcement" });
  date.addEventListener("input", () => {
    if (!edit.blog) return;
    edit.blog.date = date.value || null;
    typed();
  });
  const hosts = el("div", { class: "vp-who", role: "group", "aria-label": "Written as" });
  for (const host of Object.keys(BLOG_HOST) as BlogHost[]) {
    const b = button(`sd:host:${host}`, "", () => {
      if (!edit.blog || locked() || edit.blog.host === host) return;
      edit.blog.host = host;
      typed();
    }, BLOG_HOST[host]);
    b.dataset.host = host;
    hosts.append(b);
  }

  const CONTENT: Record<FieldKey, [box: HTMLElement, ...nodes: HTMLElement[]]> = {
    title: [title, title],
    description: [description, description, all],
    tags: [tagIn, tagList, el("div", { class: "sd-add" }, tagIn, addTag)],
    playlists: [addList, picked, addList, more],
    settings: [settings, settings],
    blog: [date, el("div", { class: "sd-bl" }, date, hosts), el("p", { class: "sd-t" }, "A short post on the AE site that says the stream is coming. Without a day, none is made.")],
  };
  function partOf(field: FieldKey): Part {
    const icon = el("span", { class: "sd-i" });
    const line = el("span", { class: "sd-v" });
    const toggle = button(`sd:open:${field}`, "btn btn-quiet vc-b", () => {
      if (edit.open.has(field)) edit.open.delete(field);
      else edit.open.add(field);
      refresh();
    });
    const [box, ...nodes] = CONTENT[field];
    const notes = el("ul", { class: "sd-ws" });
    const err = el("p", { class: "vd-err", role: "alert", id: `${id}-${field}-e` });
    const content = el("div", { class: "sd-o", id: `${id}-${field}-o` }, ...nodes, err, notes);
    toggle.setAttribute("aria-controls", content.id);
    const root = el("section", { class: "sd-p", "data-part": field, "aria-label": FIELD_NAME[field] }, el("div", { class: "sd-r" }, icon, el("b", {}, FIELD_NAME[field]), line, toggle), content);
    return { root, icon, line, toggle, content, notes, err, box };
  }

  // ── around them ──
  const failed = el("p", { class: "vp-note is-err" });
  const newerWords = el("span", { id: `${id}-n` });
  const newer = el("div", { class: "vd-new", role: "status" }, newerWords, button("sd:take", "vp-lnk", take, "Take the newer one"));
  const note = el("p", { class: "vp-note" });
  const go = button("sd:publish", "btn btn-primary vc-b", publish);
  const not = button("sd:dismiss", "btn btn-quiet vc-b", () => {
    if (mayDismiss()) dismiss();
  });
  const againAt = el("div", { class: "sd-ag" });
  const root = el("div", { class: "sd-f" }, failed, newer, list, note, el("div", { class: "sd-acts" }, go, not, againAt));

  function settingsRows(): void {
    settings.replaceChildren(...shown.settings.map((one) => el("li", {}, el("b", {}, `${one.label}: `), one.now === one.then ? `${one.now}, stays` : `${one.now}, becomes ${one.then}`)));
    if (!settings.childNodes.length) settings.append(el("li", {}, "Nothing changes."));
  }
  function marks(field: FieldKey, part: Part): void {
    const notes = shown.notes.filter((one) => one.field === field);
    part.icon.replaceChildren(notes.length ? videoCheckIcon("warn", 18) : checkIcon());
    part.root.classList.toggle("is-due", !!notes.length);
    part.notes.replaceChildren(...notes.map((one) => el("li", { class: "sd-n" }, videoCheckIcon("warn", 17), el("span", {}, one.text))));
  }
  /** A newer draft with other stream settings: draw them, so that nothing goes out that was not on screen. True when it did. */
  function newSettings(): boolean {
    if (!state || JSON.stringify(state.draft.settings) === JSON.stringify(shown.settings)) return false;
    const notes = [...edit.from.notes.filter((one) => one.field !== "settings"), ...state.draft.notes.filter((one) => one.field === "settings")];
    shown = { ...edit.from, settings: state.draft.settings, notes };
    const part = parts.get("settings")!;
    settingsRows();
    marks("settings", part);
    say(changed, "These changed in the newer draft.");
    settings.after(changed);
    edit.open.add("settings");
    return true;
  }
  /** What is wrong, with what only the date box knows: a half typed day reads as none, which would drop the announcement. */
  function wrongs(): Partial<Record<FieldKey, string>> {
    const wrong = problemsOf(sendable(edit), todayOf(now()), state!.day);
    if (edit.blog && date.validity.badInput) wrong.blog = "Finish the date, or clear it.";
    return wrong;
  }

  function fill(): void {
    tried = whole = adding = false;
    shown = edit.from;
    changed.remove();
    title.value = edit.title;
    description.value = edit.description;
    tagIn.value = edit.tag;
    date.value = edit.blog?.date ?? "";
    parts.clear();
    for (const field of fieldsOf(edit.from)) {
      const part = partOf(field);
      marks(field, part);
      parts.set(field, part);
    }
    settingsRows();
    list.replaceChildren(...[...parts.values()].map((part) => part.root));
  }

  /** Every word that follows the typing, set only where it is new. */
  function refresh(): void {
    if (!state) return;
    const wrong = tried ? wrongs() : {};
    const count: Partial<Record<FieldKey, [n: number, of: number]>> = { title: [edit.title.trim().length, MAX_TITLE], description: [bytesOf(edit.description), MAX_DESCRIPTION], tags: [tagsSize(withTags(edit.tags, edit.tag)), MAX_TAGS] };
    for (const [field, part] of parts) {
      const open = edit.open.has(field);
      const notes = shown.notes.filter((one) => one.field === field);
      const at = count[field];
      part.content.hidden = !open;
      part.toggle.setAttribute("aria-expanded", String(open));
      const words = open ? "Close" : field === "settings" ? "Show" : "Change";
      say(part.toggle, words);
      part.toggle.setAttribute("aria-label", `${words}: ${FIELD_NAME[field]}`);
      say(part.line, open ? (at ? `${at[0].toLocaleString("en-US")} of ${at[1].toLocaleString("en-US")} characters` : "") : notes.length && !edit.typed ? notes.map((one) => one.text).join(" ") : lineOf(field, edit, shown));
      part.line.classList.toggle("is-due", open ? !!at && at[0] > at[1] : !!notes.length && !edit.typed);
      part.line.classList.toggle("is-n", open);
      say(part.err, wrong[field] ?? "");
      part.box.toggleAttribute("aria-invalid", !!wrong[field]);
      if (wrong[field]) {
        part.box.setAttribute("aria-invalid", "true");
        part.box.setAttribute("aria-describedby", part.err.id);
      } else part.box.removeAttribute("aria-describedby");
    }
    const lines = edit.description.split("\n").length;
    description.rows = whole ? Math.max(lines, FEW_LINES) : Math.min(lines, FEW_LINES);
    description.classList.toggle("is-all", whole);
    all.hidden = lines <= FEW_LINES;
    say(all, whole ? "Show less" : `and ${lines - FEW_LINES} more ${lines === FEW_LINES + 1 ? "line" : "lines"}`);
    all.setAttribute("aria-expanded", String(whole));
    chips(tagList, edit.tags, "remove", null, (name) => change(tagList, name, () => (edit.tags = edit.tags.filter((tag) => tag !== name)), tagIn));
    const rest = edit.from.playlist_choices.filter((name) => !edit.playlists.includes(name));
    more.hidden = !adding || !rest.length;
    addList.hidden = !rest.length;
    chips(picked, edit.playlists, "remove", edit.from.playlists[0] ?? null, (name) => change(picked, name, () => (edit.playlists = edit.playlists.filter((one) => one !== name)), addList));
    chips(more, rest, "add", null, (name) => change(more, name, () => (edit.playlists = [...edit.playlists, name]), picked.querySelector<HTMLElement>("li:last-child button") ?? go));
    say(addList, adding && rest.length ? "Close" : "Add");
    addList.setAttribute("aria-label", adding ? "Close the playlists" : "Add a playlist");
    addList.setAttribute("aria-expanded", String(!more.hidden));
    for (const b of hosts.querySelectorAll<HTMLElement>("button")) b.setAttribute("aria-pressed", String(edit.blog?.host === b.dataset.host));
    date.min = todayOf(now());
    date.max = state.day;
    for (const box of [title, description, tagIn, date]) box.readOnly = locked();

    newer.hidden = !stale();
    say(newerWords, stale() ? `A newer draft came.${edit.typed ? " What you typed is still here." : ""}` : "");
    const label = state.saving === "publish" ? "Saving" : "Put it on YouTube";
    if (go.textContent !== label) go.replaceChildren(checkIcon(), label);
    say(not, state.saving === "dismiss" ? "Saving" : "Not now");
    for (const [b, may, mine] of [[go, mayPublish(), "publish"], [not, mayDismiss(), "dismiss"]] as const) {
      if (may) b.removeAttribute("aria-disabled");
      else b.setAttribute("aria-disabled", "true");
      if (!may && stale()) b.setAttribute("aria-describedby", newerWords.id);
      else b.removeAttribute("aria-describedby");
      if (state.saving === mine) b.setAttribute("aria-busy", "true");
      else b.removeAttribute("aria-busy");
    }
  }

  function publish(): void {
    if (!state || !mayPublish()) return;
    if (newSettings()) return refresh(); // this press was made before they showed
    tried = true;
    if (edit.tag.trim()) {
      edit.tags = withTags(edit.tags, edit.tag);
      tagIn.value = edit.tag = "";
      typed();
    }
    const wrong = wrongs();
    const bad = [...parts.keys()].filter((field) => wrong[field]);
    for (const field of bad) edit.open.add(field);
    refresh();
    if (!bad.length) return send();
    const part = parts.get(bad[0]!)!;
    (part.box.hidden ? part.toggle : part.box).focus();
  }
  function take(): void {
    if (!state || state.saving) return;
    edit = freshDetails(video, state.draft);
    fill();
    refresh();
    parts.values().next().value?.toggle.focus({ preventScroll: true });
  }

  fill();
  return {
    video,
    root,
    // Another edit means that what was here is sent or thrown away.
    holds: (draft) => detailsEdit(video, draft) === edit,
    update: (next) => {
      state = next;
      say(failed, next.failed ?? "");
      say(note, next.note?.text ?? "");
      note.className = `vp-note is-${next.note?.tone ?? "info"}`;
      note.setAttribute("role", next.note?.tone === "err" ? "alert" : "status");
      if (againAt.innerHTML !== (next.again?.outerHTML ?? "")) againAt.replaceChildren(...(next.again ? [next.again] : []));
      newSettings();
      refresh();
      return headWords(shown);
    },
  };
}
