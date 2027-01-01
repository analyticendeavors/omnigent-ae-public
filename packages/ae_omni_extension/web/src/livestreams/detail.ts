// One stream, open (2026-12-21, the voted streams screen; the pane's rules are from 2026-12-11): its channel, day
// and days away with YouTube and Skip, its title, then the tasks in three groups, Open now (exactly what its row
// counts), Later and Done, beside its emails (mail.ts).
//
// Every guest-derived string (name, email, title, drafts) is set as text. The one link that opens is youtube_url,
// rewritten by youtubeHref to a shape the host admits (isAeYoutubeVideoUrl in the patched aeExternalUrls.ts),
// through the page's adapter: the Admin Center's frame cannot open a window itself.
//
// The pane draws; it never writes. Each click calls the hooks the schedule (view.ts) passes in, which apply the
// change at once, POST it, and put it back with a message if the server refuses.

import { el } from "../dom";
import { checkIcon, copyIcon, restoreIcon, skipIcon, youtubeIcon } from "../icons";
import { mailWaiting, type MailHooks, type MailState, renderMail } from "./mail";
import {
  canToggle,
  daysText,
  dayText,
  type Field,
  type FieldValue,
  fieldOf,
  hasAired,
  type Host,
  hostValue,
  isOn,
  longDate,
  openTone,
  setByText,
  shownGuest,
  type Slot,
  type SlotDetail,
  stateWord,
  type StepId,
  type TaskId,
  toggleValue,
  youtubeHref,
} from "./model";
import { draftHtml } from "../socialWords";
import { chan } from "./rows";

export interface DetailHooks extends MailHooks {
  write(field: Field, value: FieldValue, label: string): void;
  open(url: string): void;
  /** Read the stream again after a read that failed. */
  retry(): void;
}

export interface DetailState {
  slot: Slot;
  /** null while the slot's detail is being read. */
  detail: SlotDetail | null;
  /** The detail could not be read (the slot's own facts still show). */
  readError: string | null;
  /** A write is out: every tick waits for it. */
  busy: boolean;
  message: { kind: "ok" | "error"; text: string } | null;
  /** The box with the text a failed copy left for the person to select (copyBox). */
  copyFallback: HTMLElement | null;
  mail: MailState;
  /** What the page adds above the tasks (the Admin Center's YouTube details). */
  above?: HTMLElement | null;
}

export const HOSTS: ReadonlyArray<{ id: Host; label: string }> = [
  { id: "reid", label: "Reid" },
  { id: "steve", label: "Steve" },
  { id: "joint", label: "Joint" },
];

/** The detail heading's id for a slot (the row's aria-controls points at the pane). */
export const detailId = (key: string): string => `ls-det-${key}`;
export const headingId = (key: string): string => `ls-det-h-${key}`;

const boxNode = (on: boolean, name?: string): HTMLElement =>
  el("i", { class: `ls-box${on ? " is-on" : ""}`, role: name ? "img" : undefined, "aria-label": name, "aria-hidden": name ? undefined : "true" }, on ? checkIcon() : null);

/**
 * A button with its icon and one or two words; *name* is what it says to a screen reader, starting with them.
 * *disabled* is aria-disabled only, as on the ticks: a disabled button would drop the focus while a save is out.
 */
function action(text: string, name: string, icon: SVGElement, fk: string, run: () => void, options: { title?: string; disabled?: boolean } = {}): HTMLButtonElement {
  const node = el("button", { type: "button", class: "btn btn-quiet ls-btn", "data-fk": fk, "aria-label": name === text ? undefined : name, title: options.title, "aria-disabled": options.disabled ? "true" : undefined }, icon, text);
  node.addEventListener("click", () => {
    if (!options.disabled) run();
  });
  return node;
}

interface RowExtras {
  /** The quiet line under the name. */
  sub?: string;
  /** The quiet words at the right. */
  note?: string;
  /** What the sub line, or the note, says in full on hover. */
  full?: string;
  control?: Node | null;
}

const rowParts = (label: string, sub?: string, full?: string): HTMLElement =>
  el("span", { class: "ls-t" }, el("span", { class: "ls-lbl" }, label), sub ? el("span", { class: "ls-tsub", title: full }, sub) : null);

/**
 * A task a person can tick: the box and the name are one checkbox. A true the pipeline found shows ticked but
 * cannot be taken back (aria-disabled), as decided for the cutover.
 */
function tick(state: DetailState, hooks: DetailHooks, field: Field, label: string, extras: RowExtras = {}): HTMLElement {
  const value = fieldOf(state.detail as SlotDetail, field);
  const on = isOn(value);
  const can = canToggle(value);
  const by = setByText(value);
  const control = el(
    "button",
    {
      type: "button",
      role: "checkbox",
      class: "ls-tick",
      "aria-checked": String(on),
      "data-fk": `tick:${field}`,
      "aria-disabled": !can || state.busy ? "true" : undefined,
      title: can ? (on ? "Take the tick back" : "Mark done") : "Found by the pipeline; it stays ticked",
    },
    boxNode(on),
    rowParts(label, extras.sub),
  );
  control.addEventListener("click", () => {
    if (!can || state.busy) return;
    hooks.write(field, toggleValue(value), label);
  });
  const note = by || extras.note;
  return el("div", { class: "ls-task" }, control, note ? el("span", { class: "ls-note", title: by ? setByText(value, true) : undefined }, note) : null, extras.control ?? null);
}

/** A line the pipeline reads and no one sets: its box is not a control. */
function status(on: boolean, label: string, extras: RowExtras = {}): HTMLElement {
  return el(
    "div",
    { class: "ls-task" },
    el("span", { class: "ls-tick is-static" }, boxNode(on, on ? "done" : "not yet"), rowParts(label, extras.sub, extras.full)),
    extras.note ? el("span", { class: "ls-note" }, extras.note) : null,
    extras.control ?? null,
  );
}

function hostRow(state: DetailState, hooks: DetailHooks): HTMLElement {
  const detail = state.detail as SlotDetail;
  const current = fieldOf(detail, "host");
  const chosen = (current.value as Host | null) ?? detail.host;
  const group = el("div", { class: "ls-seg", role: "radiogroup", "aria-label": "Host" });
  for (const host of HOSTS) {
    const on = chosen === host.id;
    const node = el(
      "button",
      {
        type: "button",
        role: "radio",
        class: on ? "is-on" : "",
        "aria-checked": String(on),
        "data-fk": `host:${host.id}`,
        "aria-disabled": state.busy ? "true" : undefined,
        // Only the chosen host (or the first when none is) is a tab stop; the arrows move between them.
        tabindex: on || (!chosen && host.id === "reid") ? "0" : "-1",
      },
      host.label,
    );
    node.addEventListener("click", () => {
      if (state.busy) return;
      if (on && current.source !== "override") return;
      hooks.write("host", on ? null : hostValue(detail, host.id), `Host: ${host.label}`);
    });
    group.append(node);
  }
  group.addEventListener("keydown", (event) => {
    if (!["ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown"].includes(event.key)) return;
    const radios = [...group.querySelectorAll<HTMLButtonElement>('[role="radio"]')];
    const at = radios.indexOf(document.activeElement as HTMLButtonElement);
    if (at < 0) return;
    event.preventDefault();
    const step = event.key === "ArrowLeft" || event.key === "ArrowUp" ? -1 : 1;
    radios[(at + step + radios.length) % radios.length]?.focus();
  });
  const by = setByText(current);
  let reset: HTMLElement | null = null;
  if (by) {
    reset = el("button", { type: "button", class: "ls-link", "data-fk": "host:reset", "aria-disabled": state.busy ? "true" : undefined, title: "Clear the host set by hand and use the one the pipeline chose" }, "Use the pipeline's");
    reset.addEventListener("click", () => {
      if (!state.busy) hooks.write("host", null, "Host");
    });
  }
  const row = status(!!chosen, "Host", { sub: by, full: by ? setByText(current, true) : undefined, control: group });
  if (reset) row.querySelector(".ls-tsub")?.append(" ", reset);
  row.classList.add("ls-host");
  return row;
}

type Group = "open" | "later" | "done";
interface Line {
  group: Group;
  node: HTMLElement;
}

const noGuest = (slot: Slot): boolean => slot.state === "no_guest" || slot.state === "placeholder";

/** An empty slot's one task: book a guest, with the pipeline's own words for how soon. */
function bookLine(slot: Slot): Line {
  const guest = slot.steps?.find((step) => step.id === "guest")?.status;
  const now = guest === "late" || guest === "due";
  const sub = guest === "late" ? "Book one soon, or skip this stream" : slot.state === "placeholder" ? "The calendar event has no guest yet" : undefined;
  return { group: now ? "open" : "later", node: status(false, "Book a guest", { sub }) };
}

const TASK_NAMES: Record<TaskId, string> = {
  host: "Host",
  "content-request": "Content request sent",
  content: "Content received",
  test: "Equipment test",
  event: "YouTube and StreamYard",
  "promo-reid": "Reid's LinkedIn post",
  "promo-steve": "Steve's LinkedIn post",
  "paid-promotion": "Paid promotion",
};

/** Every line, in the order the work happens. */
function taskLines(state: DetailState, hooks: DetailHooks): Line[] {
  const detail = state.detail as SlotDetail;
  const { slot } = state;
  const open = new Set<TaskId>(detail.open ?? []);
  const on = (field: Field): boolean => isOn(fieldOf(detail, field));
  const groupOf = (task: TaskId | null, done: boolean): Group => (done ? "done" : task && open.has(task) ? "open" : "later");
  const copy = (kind: "email" | "draft", name: string, fk: string, text: string | null | undefined, what: string, field: Field): HTMLElement | null =>
    text && !on(field) ? action(`Copy ${kind}`, `Copy ${kind}: ${name}`, copyIcon(), fk, () => hooks.copy(text, what, kind === "draft" ? draftHtml(text) : undefined)) : null;
  const ticked = (task: TaskId | null, field: Field, label: string, extras: RowExtras = {}): Line => ({ group: groupOf(task, on(field)), node: tick(state, hooks, field, label, extras) });

  const aired = hasAired(slot);
  const deadline = dayText(detail.content_deadline);
  const test = fieldOf(detail, "equipmentTest");
  const both = detail.event_found && detail.streamyard_found;
  const eventNote = both ? undefined : detail.event_found ? "YouTube found, StreamYard not yet" : detail.streamyard_found ? "StreamYard found, YouTube not yet" : "Not found yet";
  const waits = (field: Field): string | undefined => (aired || on(field) ? undefined : "after it airs");
  const hostDone = !!(fieldOf(detail, "host").value ?? detail.host);
  const host: Line = { group: groupOf("host", hostDone), node: hostRow(state, hooks) };
  const lines: Line[] = [
    ...(noGuest(slot) ? [bookLine(slot)] : []),
    host,
    ticked("content-request", "contentRequestSent", TASK_NAMES["content-request"], { control: copy("email", "content request", "copy:content", detail.content_request_template, "Content request", "contentRequestSent") }),
    ticked("content", "contentReceived", TASK_NAMES.content, { sub: deadline && !on("contentReceived") ? `Due ${deadline}` : undefined }),
    ticked("test", "equipmentTest", detail.equipment_test_date ? `${TASK_NAMES.test}, ${dayText(detail.equipment_test_date)}` : TASK_NAMES.test, {
      sub: isOn(test) ? undefined : "No test on the calendar",
      control: copy("email", "equipment test", "copy:test", detail.equipment_test_template, "Equipment test", "equipmentTest"),
    }),
    { group: groupOf("event", both), node: status(both, TASK_NAMES.event, { sub: eventNote }) },
    ticked("promo-reid", "linkedinReidPosted", TASK_NAMES["promo-reid"], { control: copy("draft", "Reid's LinkedIn post", "copy:Reid", detail.drafts?.reid, "Reid's draft", "linkedinReidPosted") }),
    ticked("promo-steve", "linkedinStevePosted", TASK_NAMES["promo-steve"], { control: copy("draft", "Steve's LinkedIn post", "copy:Steve", detail.drafts?.steve, "Steve's draft", "linkedinStevePosted") }),
  ];
  // A skipped or empty slot has no stream to wrap up, and a past one with no guest is "done" with that step not needed.
  const airs = ["booked", "wrapup", "done"].includes(detail.state) && detail.steps?.find((step) => step.id === "wrapup")?.status !== "na";
  const wrapUp = [
    ticked("paid-promotion", "adRun", TASK_NAMES["paid-promotion"], { note: waits("adRun") }),
    ticked(null, "blogPublished", "Blog post", { note: waits("blogPublished") }),
  ];
  // What a past stream with nothing to wrap up never got done is no longer to do. Its host can still be set.
  const kept = aired && !airs ? lines.filter((line) => line.group !== "later" || line === host) : lines;
  return [...kept, ...wrapUp.filter((line) => airs || line.group === "done")];
}

/** The step of the row a task belongs to. */
const TASK_STEP: Record<TaskId, StepId> = {
  host: "host",
  "content-request": "content",
  content: "content",
  test: "test",
  event: "event",
  "promo-reid": "promo",
  "promo-steve": "promo",
  "paid-promotion": "wrapup",
};

/**
 * What the row alone knows, until the stream itself is read: its open tasks by name, as many as its own "3 open"
 * counts, the other tasks of those steps, then the steps none of them belongs to. The server names every task of a
 * due or late step that is not done, so one it leaves out is done. The blog post is the exception: it has no id, so
 * the row does not say, and the line beside it says that.
 */
function stepLines(slot: Slot): Line[] {
  const open = (Object.keys(TASK_NAMES) as TaskId[]).filter((task) => slot.open?.includes(task));
  const told = new Set<StepId>(open.map((task) => TASK_STEP[task]));
  const others = (Object.keys(TASK_NAMES) as TaskId[]).filter((task) => told.has(TASK_STEP[task]) && !open.includes(task));
  if (noGuest(slot)) told.add("guest");
  return [
    ...(noGuest(slot) ? [bookLine(slot)] : []),
    ...open.map((task): Line => ({ group: "open", node: status(false, TASK_NAMES[task], { sub: task === "paid-promotion" ? "Blog post: not read yet" : undefined }) })),
    ...others.map((task): Line => ({ group: "done", node: status(true, TASK_NAMES[task]) })),
    ...(slot.steps ?? [])
      .filter((step) => step.status !== "na" && !told.has(step.id))
      .map((step): Line => ({ group: step.status === "done" ? "done" : "later", node: status(step.status === "done", step.label) })),
  ];
}

function groupNodes(slot: Slot, lines: Line[]): HTMLElement[] {
  const names: Array<[Group, string]> = [
    ["open", "Open now"],
    ["later", hasAired(slot) ? "Not done" : "Later"],
    ["done", "Done"],
  ];
  return names.flatMap(([group, name]) => {
    const rows = lines.filter((line) => line.group === group);
    if (!rows.length) return [];
    const tone = group === "open" ? ` is-${openTone(slot)}` : "";
    return [el("div", { class: `ls-sub is-${group}${tone}`, role: "group", "aria-label": name }, el("h4", { class: "ls-lab" }, `${name}, ${rows.length}`), ...rows.map((line) => line.node))];
  });
}

/** Skip, or the way back; nothing when the pipeline skipped the stream and no hand-set value could be cleared. */
function skipButton(state: DetailState, hooks: DetailHooks): HTMLElement | null {
  const detail = state.detail as SlotDetail;
  const skip = fieldOf(detail, "skip");
  const skipped = isOn(skip) || detail.state === "skipped";
  if (!skipped) {
    return action("Skip", "Skip this stream", skipIcon(), "skip", () => hooks.write("skip", true, "Skip this stream"), {
      disabled: state.busy,
      title: "Mark this stream skipped; the pipeline stops asking for a guest",
    });
  }
  // The way back never sends true: it clears the value set by hand with null.
  if (!isOn(skip) && skip.source !== "override") return null;
  const can = canToggle(skip);
  const back: FieldValue = isOn(skip) ? toggleValue(skip) : null;
  return action("Bring back", "Bring back this stream", restoreIcon(), "skip", () => hooks.write("skip", back, "Bring back this stream"), {
    disabled: state.busy || !can,
    title: can ? "Clear the skip and put the stream back on the schedule" : "The pipeline marked this stream skipped",
  });
}

function youtubeLink(href: string, hooks: DetailHooks): HTMLAnchorElement {
  const node = el("a", { class: "btn btn-quiet ls-btn ls-yt", href, target: "_blank", rel: "noopener noreferrer", "data-fk": "youtube", title: "Open the stream's YouTube page" }, youtubeIcon(16), "YouTube");
  node.addEventListener("click", (event) => {
    event.preventDefault();
    hooks.open(href);
  });
  return node;
}

/** The title, and a quiet line for what it leaves out: the guest's name and email address, who skipped it. *full* is the hover. */
function titleParts(slot: Slot, detail: SlotDetail | null): { title: string; facts: string; full: string } {
  const guest = shownGuest(slot);
  const title = detail?.title || slot.title || guest.text;
  const said = title.toLowerCase().includes(guest.text.toLowerCase());
  const skip = detail ? fieldOf(detail, "skip") : null;
  const facts = (whole: boolean): string => {
    const by = skip ? setByText(skip, whole) : "";
    return [said ? "" : whole ? guest.full : guest.text, detail?.guest_email ?? "", by ? `${isOn(skip!) ? "Skip" : "Skip taken back,"} ${by}` : ""].filter(Boolean).join(", ");
  };
  return { title, facts: facts(false), full: [said ? guest.full : "", facts(true)].filter(Boolean).join(", ") };
}

/** The box a failed copy leaves its text in. */
export function copyBox(text: string): HTMLTextAreaElement {
  const area = el("textarea", { class: "ls-copytext", readonly: true, rows: "6", "aria-label": "Text to copy", "data-fk": "copytext" });
  area.value = text;
  return area;
}

/** Draw the stream for *state* into *root* (the panel itself is the caller's). */
export function renderDetail(root: HTMLElement, state: DetailState, hooks: DetailHooks): void {
  const { slot, detail } = state;
  const youtube = youtubeHref(detail?.youtube_url);
  const { title, facts, full } = titleParts(slot, detail);
  const word = stateWord(slot);
  const tasks = el("div", { class: "ls-tasks" });
  if (state.readError) {
    // A refresh that failed keeps the last read on screen, under a line that says so.
    const again = el("button", { type: "button", class: "btn btn-quiet ls-btn", "data-fk": "retry:stream" }, "Retry");
    again.addEventListener("click", () => hooks.retry());
    const text = detail ? `Could not refresh this stream: ${state.readError}. Showing the last read.` : `Could not read this stream: ${state.readError}`;
    tasks.append(el("div", { class: "notice notice-error ls-banner", role: "alert" }, el("span", {}, text), again));
  }
  tasks.append(...groupNodes(slot, detail ? taskLines(state, hooks) : stepLines(slot)));
  if (!detail && !state.readError) tasks.append(el("p", { class: "ls-mail-p", role: "status" }, "Reading the stream..."));
  if (state.message) {
    const bad = state.message.kind === "error";
    tasks.append(el("p", { class: `notice notice-${bad ? "error" : "ok"} ls-det-msg`, role: bad ? "alert" : "status" }, state.message.text));
  }
  if (state.copyFallback) tasks.append(state.copyFallback);
  root.replaceChildren(
    el(
      "div",
      { class: "ls-det-top" },
      chan(slot),
      el("b", { class: "ls-det-when" }, longDate(slot)),
      el("span", { class: "ls-det-days" }, [daysText(slot.days), word.toLowerCase()].filter(Boolean).join(", ")),
      el("span", { class: "ls-det-act" }, youtube ? youtubeLink(youtube, hooks) : null, detail ? skipButton(state, hooks) : null),
    ),
    el("h3", { class: "ls-det-title", id: headingId(slot.key), tabindex: "-1", title: full }, title),
    ...(facts ? [el("p", { class: "ls-det-facts", title: full }, facts)] : []),
    state.above ?? "",
    el("div", { class: "ls-cols" }, tasks, detail ? renderMail(detail, state.mail, hooks) : mailWaiting(slot.key, !!state.readError)),
  );
  root.setAttribute("aria-busy", String(state.busy));
}
