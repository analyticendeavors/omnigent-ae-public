// The Setup of one card on the Services tab (2026-12-23, vote services-r1, option 3B): two halves.
//
// "Change here" holds the fields that can be typed on this page, their hints written out, one Save and how many
// changes are not saved yet. "Set on the server" holds the rest: the name, its state, the variable name with a copy
// button, and the explanation behind the hint. Why: every field was one long column of two shapes, so what a person
// could change sat between rows that only said "change it there". A card with nothing to type says so in one line and
// its server list takes the full width.
//
// The nodes live as long as the page. update() changes only the field whose answer changed, so a poll never takes a
// typed value, the focus or an open tip. A value the server's environment holds is never sent here, so never shown.

import type { ExtensionContext } from "@omnigent/extension-sdk";
import { describeError, saidNo } from "./api";
import { askCards, type CardField, type CardRow, type CardsAnswer, getCards, goodCards, setCards } from "./cardState";
import { conflictAnswer, fetchCards, setCardSettings } from "./cardsApi";
import { el } from "./dom";
import { closeOpenHint, hint } from "./hint";
import { checkIcon, circleDashedIcon, copyIcon, externalLinkIcon } from "./icons";
import { copyText } from "./lot";
import { openOrShow } from "./openLink";
import { withTimeout } from "./requestTimeout";

export const DOCS_PATH = "docs/features/admin-center.md";
// The public mirror: the private repo's link is dead for anyone outside it.
const DOCS_URL = `https://github.com/analyticendeavors/omnigent-ae-public/blob/main/${DOCS_PATH}`;
export const NOTHING_TO_TYPE = "Values set on the server win, so they are changed there. Nothing to type here.";
export const NOTHING_SET = "These are read from the server's environment, so they are changed there. Nothing to type here.";
export const SAVING_PAUSED = "Saving is paused: the server cannot read its saved card file.";
/** The Git card's "one token per account" field: gitSetup.ts draws it as rows. */
const GIT_TOKENS = "AE_GIT_TOKEN_";

export interface SetupState {
  /** The server cannot read its saved card file: nothing can be saved. */
  frozen: boolean;
  /** The board shows the card as not set up on this server. */
  notSetUp: boolean;
}

export interface SetupHooks {
  /** Take the page's one write at a time; false while another write runs. */
  begin: () => boolean;
  end: () => void;
  /** The number of changes not saved yet changed. */
  onEdit: () => void;
  /** The Git card's tokens (gitSetup.ts): this node is moved in once and never built again. */
  extra?: HTMLElement;
}

export interface CardSetup {
  node: HTMLElement;
  update: (row: CardRow, state: SetupState) => void;
  /** How many typed changes are not saved. */
  unsaved: () => number;
  /** Whether a save had no answer and nothing was read since: the page reads again by itself (cardsPanel.ts watch). */
  waiting: () => boolean;
  /** The tab was left: words about something that is over go; the typing and what is wrong with it stay. */
  leave: () => void;
  /** Say something beside Save. */
  say: (text: string) => void;
}

const sourceOf = (field: CardField): NonNullable<CardField["source"]> =>
  field.source ?? (field.status === "set" ? "env" : "missing");
const typable = (field: CardField): boolean => field.editable === true && sourceOf(field) !== "env";
const originalOf = (field: CardField): string =>
  field.kind === "bool" ? (field.value === "1" ? "1" : "0") : (field.value ?? "");

/**
 * Whether the server would hold *a* and *b* as the same value: it stores a list without the spaces and the repeats, and
 * ids in lower case (card_config.py), so "a/b, c/d" comes back as "a/b,c/d".
 */
function sameValue(a: string, b: string): boolean {
  const tidy = (text: string): string =>
    [...new Set(text.split(",").map((item) => item.trim().replace(/\s*=\s*/g, "=").toLowerCase()))].filter(Boolean).join(",");
  return tidy(a) === tidy(b);
}

/** "Dec 20", with the year when it is not this one; null when unreadable. */
export function dayOf(iso: string | null | undefined, now = new Date()): string | null {
  const when = iso ? new Date(iso) : null;
  if (!when || Number.isNaN(when.getTime())) return null;
  const year = when.getFullYear() === now.getFullYear() ? {} : ({ year: "numeric" } as const);
  return when.toLocaleDateString(undefined, { month: "short", day: "numeric", ...year });
}

/**
 * "Not set up: Credit amount is empty": where to look on a card that is not set up. The answer does not say which
 * fields a card needs, so an empty one is called empty, never missing: it can be optional (2026-12-23).
 */
export function missingWords(row: CardRow): string {
  // A field with a default never needs typing; one the host reads is empty here even when it is set there.
  const open = shownFields(row).filter((field) => field.status === "missing" && field.default == null);
  const here = open.filter((field) => !field.host);
  const names = (here.length ? here : open).map((field) => field.label);
  if (!names.length) return "Not set up on this server";
  const all = names.length > 2 ? [names[0], names[1], `${names.length - 2} more`] : names;
  const list = all.length === 1 ? all[0] : `${all.slice(0, -1).join(", ")} and ${all[all.length - 1]}`;
  return `Not set up: ${list} ${names.length === 1 ? "is" : "are"} ${here.length ? "empty" : "read on the host"}`;
}

/** What another admin's value is called beside a field: quoted and cut when long, on or off for a checkbox. */
const VALUE_MAX = 60;
function valueWords(field: CardField): string {
  if (field.kind === "bool") return originalOf(field) === "1" ? "on" : "off";
  const value = originalOf(field);
  return `"${value.length > VALUE_MAX ? `${value.slice(0, VALUE_MAX).trimEnd()}...` : value}"`;
}

/** The fields Setup lists for *row*: the Git card's tokens stand there as rows of accounts instead (gitSetup.ts). */
const shownFields = (row: CardRow): CardField[] => row.fields.filter((field) => row.id !== "git" || field.env !== GIT_TOKENS);

/** One sentence on where a card's values come from: "7 of 12 are set on the server, 3 use a default, 2 are empty." */
export function setupWords(row: CardRow, notSetUp: boolean): string {
  // Only what is listed below it is counted, so the numbers can be checked by eye.
  const fields = shownFields(row);
  const total = fields.length;
  if (!total) return notSetUp ? "Not set up on this server." : "Nothing to set up.";
  const is = (n: number) => (n === 1 ? "is" : "are");
  const kinds: Array<[number, (n: number) => string]> = [
    [0, (n) => `${is(n)} set on the server`],
    [0, (n) => `${is(n)} saved here`],
    [0, (n) => `${n === 1 ? "uses" : "use"} a default`],
    [0, (n) => `${is(n)} empty`],
    // The host reads these from its own file, so the server cannot tell whether they are set.
    [0, (n) => `${is(n)} read on the host`],
  ];
  for (const field of fields) {
    const source = sourceOf(field);
    kinds[source === "env" ? 0 : source === "saved" ? 1 : source === "default" ? 2 : field.host ? 4 : 3]![0] += 1;
  }
  const used = kinds.filter(([n]) => n > 0);
  const words =
    used.length === 1
      ? `${total === 1 ? "The one setting" : total === 2 ? "Both" : `All ${total}`} ${used[0]![1](total)}.`
      : `${used.map(([n, say], index) => `${n}${index === 0 ? ` of ${total}` : ""} ${say(n)}`).join(", ")}.`;
  return notSetUp ? `${missingWords(row)}. ${words}` : words;
}

/** Put *nodes* in *parent*, touching the page only when they differ, so nothing loses the focus for nothing. */
export function syncChildren(parent: HTMLElement, nodes: Node[]): void {
  if (parent.childNodes.length === nodes.length && nodes.every((node, index) => parent.childNodes[index] === node)) return;
  const active = document.activeElement;
  const inside = active instanceof HTMLElement && parent.contains(active);
  closeOpenHint();
  parent.replaceChildren(...nodes);
  if (inside && active.isConnected) active.focus({ preventScroll: true });
}

/** Set *node*'s text only when it changed: a live region with the same words stays quiet. */
export function setText(node: HTMLElement, text: string): void {
  if (node.textContent !== text) node.textContent = text;
}

export function createCardSetup(context: ExtensionContext, id: string, hooks: SetupHooks): CardSetup {
  let row: CardRow | null = null;
  let state: SetupState = { frozen: false, notSetUp: false };
  let saving = false;
  let said = "";
  // Typed but not saved, by variable name, each with the saved value it started from (*base*): a read that brings
  // another one is somebody else's change and is said. It survives a redraw, a closed row and a refused save. A
  // checkbox holds "1"/"0".
  const drafts = new Map<string, { value: string; base: string }>();
  /** What the running save sent, by variable name ("" for a cleared value); null when none runs. */
  let sending: Map<string, string> | null = null;
  /**
   * What a save sent whose fate nobody knows, until a read that began after *from* says what is saved. Until then a
   * draft stays whatever it equals: the value held here may be the old one (2026-12-23).
   */
  let unsure: { from: number; values: Map<string, string> } | null = null;
  /** The fields whose typing was dropped because the server sets them now. */
  let droppedEnvs: string[] = [];
  /** What the general error is about: a refusal stands until it is acted on, the others until a newer answer. */
  let refusedAt: { from: number; kind: "refusal" | "conflict" | "unknown" } | null = null;
  const parts = new Map<string, { sig: string; node: HTMLElement; input?: HTMLInputElement | HTMLTextAreaElement }>();

  const summary = el("strong", { class: "cs-sum" });
  const docs = el("button", { type: "button", class: "btn ae-card-docs", title: "Open the Admin Center guide" }, externalLinkIcon(), "Read the guide");
  const docsSaid = el("div", { class: "cs-docs-said" });
  docs.addEventListener("click", () =>
    void openOrShow(context, DOCS_URL, docsSaid, (line) => docsSaid.replaceChildren(...(line ? [line] : [])), "the guide"),
  );
  // Outside both halves: the half it is about can be gone with the last field that could be typed.
  const dropped = el("p", { class: "ae-card-field-status cs-dropped", role: "status" });
  const paused = el("p", { class: "ae-card-field-status cs-paused", hidden: true }, SAVING_PAUSED);
  const fields = el("div", { class: "cs-fields" });
  const save = el("button", { type: "button", class: "btn btn-primary ae-card-save" }, "Save");
  const count = el("span", { class: "ae-card-field-status cs-save-note", role: "status" });
  const refused = el("p", { class: "ae-card-error", role: "alert", "data-error-for": "", hidden: true });
  const saveRow = el("div", { class: "ae-card-save-row" }, save, count);
  const here = el("section", { class: "cs-half cs-here", "aria-label": `Change ${id} here` }, el("h4", {}, "Change here"), paused, fields, saveRow, refused, hooks.extra);
  const nothing = el("p", { class: "ae-card-field-status cs-nothing" });
  const list = el("ul", { class: "cs-srv-list" });
  const copied = el("span", { class: "ae-card-field-status cs-copied", role: "status" });
  const server = el("section", { class: "cs-half cs-server" }, el("div", { class: "cs-half-top" }, el("h4", {}, "Set on the server"), copied), list);
  const halves = el("div", { class: "cs-halves" }, here, server);
  const node = el("div", { class: "cs-setup" }, el("div", { class: "cs-sum-row" }, summary, docs), docsSaid, dropped, nothing, halves);

  save.addEventListener("click", () => void saveValues());

  const changed = (): CardField[] =>
    (row?.fields ?? []).filter(
      (field) => typable(field) && drafts.has(field.env) && (drafts.get(field.env)!.value !== originalOf(field) || !!unsure?.values.has(field.env)),
    );
  /** What this page itself sent for *env* and nothing has confirmed; undefined when nothing is open. */
  const sentFor = (env: string): string | undefined => sending?.get(env) ?? unsure?.values.get(env);

  function drawSave(): void {
    const n = changed().length;
    save.disabled = !saving && (state.frozen || n === 0);
    // Not "disabled" while it runs: a disabled button drops the focus.
    if (saving) save.setAttribute("aria-disabled", "true");
    else save.removeAttribute("aria-disabled");
    save.title = state.frozen ? "Saving is paused until the server's card file is fixed" : `Save the changed settings for ${row?.name ?? id}`;
    const words = saving ? "Saving..." : n ? `${n} ${n === 1 ? "change" : "changes"} not saved yet` : "";
    setText(count, [said, words].filter(Boolean).join(" "));
  }

  function say(text: string): void {
    said = text;
    drawDropped([]);
    drawSave();
  }

  function drawDropped(envs: string[]): void {
    droppedEnvs = envs;
    const names = envs.map((env) => row?.fields.find((field) => field.env === env)?.label ?? env);
    setText(dropped, names.length ? `What you typed in ${names.join(" and ")} was dropped: ${names.length === 1 ? "it is" : "they are"} set on the server now.` : "");
  }

  function problem(env: string, text: string | null, kind: "refusal" | "conflict" | "unknown" = "refusal"): void {
    if (env === "") refusedAt = text ? { from: askCards(), kind } : null;
    const line = env === "" ? refused : parts.get(env)?.node.querySelector<HTMLElement>(".ae-card-error");
    if (!line) return;
    line.hidden = !text;
    line.textContent = text ?? "";
    const input = parts.get(env)?.input;
    if (text) input?.setAttribute("aria-invalid", "true");
    else input?.removeAttribute("aria-invalid");
  }

  // An answer from a server whose card file cannot be read holds defaults: it says nothing about the save.
  const waiting = (): boolean => unsure !== null && (state.frozen || goodCards() <= unsure.from);

  /** The words under Save go, except those that say a save's fate is not known: they stay until a read says it. */
  function clearRefusal(): void {
    if (refusedAt?.kind !== "unknown" || !waiting()) problem("", null);
  }

  function typed(field: CardField, input: HTMLInputElement | HTMLTextAreaElement): void {
    const next = field.kind === "bool" ? ((input as HTMLInputElement).checked ? "1" : "0") : input.value;
    // Measured against the answer held now, not the one the input was built from.
    const now = row?.fields.find((item) => item.env === field.env) ?? field;
    // While a save runs the value held now is about to change, so the old one typed again is a change too.
    if (next === originalOf(now) && sentFor(field.env) === undefined) drafts.delete(field.env);
    else drafts.set(field.env, { value: next, base: drafts.get(field.env)?.base ?? originalOf(now) });
    drawOther(now);
    input.toggleAttribute("data-edited", drafts.has(field.env));
    said = "";
    problem(field.env, null);
    clearRefusal();
    drawSave();
    hooks.onEdit();
  }

  /** Beside a field with a draft: the value another admin saved since it was typed. */
  function drawOther(field: CardField): void {
    const line = parts.get(field.env)?.node.querySelector<HTMLElement>(".cs-other");
    if (!line) return;
    const draft = drafts.get(field.env);
    const held = originalOf(field);
    // With the card file unreadable the values shown are defaults, not somebody's; and our own save is not somebody's.
    const other = draft && !state.frozen && held !== draft.base && held !== draft.value && held !== sentFor(field.env);
    const what = held === "" ? "cleared this value" : `saved ${valueWords(field)}`;
    setText(line, other ? `Somebody ${what} meanwhile. Saving puts yours in its place.` : "");
    line.hidden = !other;
    if (other && held.length > VALUE_MAX) line.title = held;
    else line.removeAttribute("title");
  }

  function inputFor(field: CardField, hintId: string): HTMLInputElement | HTMLTextAreaElement {
    const common = {
      id: `ae-card-in-${id}-${field.env}`,
      "data-env": field.env,
      "aria-label": field.label,
      "aria-describedby": `${hintId} ae-card-other-${id}-${field.env}`,
      placeholder: field.kind === "bool" ? undefined : (field.default ?? ""),
    };
    let input: HTMLInputElement | HTMLTextAreaElement;
    if (field.kind === "list") input = el("textarea", { ...common, rows: "1", class: "ae-card-input" });
    else if (field.kind === "bool") input = el("input", { ...common, type: "checkbox", class: "ae-card-check" });
    else {
      const type = field.kind === "number" ? "number" : field.kind === "date" ? "date" : "text";
      input = el("input", { ...common, type, ...(type === "number" ? { step: "any", inputmode: "decimal" } : {}), class: "ae-card-input" });
    }
    input.addEventListener(field.kind === "bool" ? "change" : "input", () => typed(field, input));
    return input;
  }

  /** What stands under a field that can be typed: its hint, then where the value it has now comes from. */
  function hereNote(field: CardField): Array<Node | string> {
    const source = sourceOf(field);
    if (field.value != null) {
      const day = dayOf(field.saved_at);
      const clear = el("button", { type: "button", class: "ae-card-clear", title: "Remove the saved value", "aria-label": `Clear the saved ${field.label}` }, "Clear");
      clear.disabled = state.frozen;
      clear.addEventListener("click", () => void saveValues({ [field.env]: null }));
      return [field.saved_by ? `Saved by ${field.saved_by}${day ? ` on ${day}` : ""}. ` : "Saved here. ", clear];
    }
    if (source !== "default" || field.default == null) return ["Not set."];
    // Most hints name the default already; it is said once.
    return [/\bdefault\b/i.test(field.hint) ? "Type to change it." : `Default ${field.default}. Type to change it.`];
  }

  function hereField(field: CardField): HTMLElement {
    const hintId = `ae-card-hint-${id}-${field.env}`;
    // The input is kept when only the words around it changed: what is typed in it, its focus and its caret stay.
    const old = parts.get(field.env)?.input;
    const input = old?.getAttribute("data-kind") === field.kind ? old : inputFor(field, hintId);
    input.setAttribute("data-kind", field.kind);
    if (field.kind !== "bool") input.setAttribute("placeholder", field.default ?? "");
    const node_ = el(
      "div",
      { class: "ae-card-field", "data-field": field.env, "data-kind": field.kind },
      el("label", { class: "ae-card-field-label", for: input.id }, field.label),
      input,
      el("p", { class: "ae-card-field-status cs-hint", id: hintId }, field.hint ? `${field.hint} ` : null, ...hereNote(field)),
      el("p", { class: "cs-other", id: `ae-card-other-${id}-${field.env}`, role: "status", hidden: true }),
      el("div", { class: "ae-card-error", role: "alert", "data-error-for": field.env, hidden: true }),
    );
    parts.set(field.env, { sig: "", node: node_, input });
    return node_;
  }

  function serverField(field: CardField): HTMLElement {
    const source = sourceOf(field);
    const kind = source === "env" ? "set" : source === "default" ? "default" : field.host ? "host" : source === "saved" ? "set" : "missing";
    const unit = field.unit ?? "item";
    const word =
      kind === "set"
        ? typeof field.count === "number"
          ? `for ${field.count} ${field.count === 1 ? unit : unit.endsWith("y") ? `${unit.slice(0, -1)}ies` : `${unit}s`}`
          : ""
        : { default: "default", host: "on the host", missing: "not set" }[kind];
    const more =
      kind === "default" && field.default != null
        ? ` Default: ${field.default}`
        : kind === "host"
          ? " Set on the host, in config/host.env. The server cannot see whether it is set there."
          : "";
    // A name that ends in an underscore is the start of one name per account or capacity.
    const prefix = field.env.endsWith("_");
    const copyWords = `Copy the ${prefix ? "start of the " : ""}variable name`;
    const copy = el("button", { type: "button", class: "ae-card-copy", "aria-label": `${copyWords} ${field.env}`, title: copyWords });
    copy.appendChild(copyIcon());
    copy.addEventListener("click", () => {
      void copyText(field.env).then((ok) => {
        copied.textContent = ok ? `Copied ${field.env}${prefix ? `, the part before the ${unit}` : ""}` : `Copy is not available here. Select ${field.env} by hand.`;
      });
    });
    const node_ = el(
      "li",
      { class: "cs-srv", "data-field": field.env, "data-status": kind },
      el("span", { class: "cs-srv-icon", "aria-hidden": "true" }, kind === "set" || kind === "default" ? checkIcon() : circleDashedIcon()),
      el("span", { class: "cs-srv-name" }, field.label, kind === "set" ? el("span", { class: "sr-only" }, " is set") : null, hint(`${field.hint}${more}`, field.label)),
      word ? el("span", { class: "ae-card-field-status cs-srv-word" }, word) : null,
      el("code", {}, field.env, prefix ? el("span", { class: "cs-each" }, `<one for each ${unit}>`) : null),
      copy,
    );
    parts.set(field.env, { sig: "", node: node_ });
    return node_;
  }

  function fieldNode(field: CardField): HTMLElement {
    const sig = JSON.stringify([field, typable(field) && state.frozen]);
    const held = parts.get(field.env);
    if (held?.sig === sig) return held.node;
    const wasError = held?.node.querySelector<HTMLElement>(".ae-card-error:not([hidden])")?.textContent ?? null;
    const node_ = typable(field) ? hereField(field) : serverField(field);
    parts.get(field.env)!.sig = sig;
    if (wasError && typable(field)) problem(field.env, wasError);
    return node_;
  }

  function update(next: CardRow, nextState: SetupState): void {
    row = next;
    state = nextState;
    const shown = shownFields(next);
    const mine = shown.filter(typable);
    const rest = shown.filter((field) => !typable(field));
    // Nobody can see or change a draft of a field the server took over, so Save must not send it later.
    const gone = [...drafts.keys()].filter((env) => !mine.some((field) => field.env === env));
    for (const env of gone) drafts.delete(env);
    // Said until something newer is, or until the field can be typed in again.
    drawDropped([...droppedEnvs.filter((env) => !mine.some((field) => field.env === env)), ...gone]);
    // The first good read after a save without an answer says what is saved.
    if (unsure && goodCards() > unsure.from && !state.frozen) {
      rebase(next.fields, unsure.values);
      unsure = null;
    }
    // A field that left this half (the server's environment sets it now) hands its focus to the next one.
    const active = document.activeElement;
    const held = active instanceof HTMLElement && node.contains(active) ? active : null;
    syncChildren(fields, mine.map(fieldNode));
    syncChildren(list, rest.map(fieldNode));
    for (const field of mine) {
      const input = parts.get(field.env)!.input!;
      const draft = drafts.get(field.env);
      // An unreadable card file brings defaults: nothing typed is measured against them.
      if (draft && draft.value === originalOf(field) && sentFor(field.env) === undefined && !state.frozen) {
        drafts.delete(field.env);
        problem(field.env, null);
      }
      if (!drafts.has(field.env)) {
        if (field.kind === "bool") (input as HTMLInputElement).checked = originalOf(field) === "1";
        else if (input.value !== originalOf(field)) input.value = originalOf(field);
      }
      input.toggleAttribute("data-edited", drafts.has(field.env));
      input.disabled = state.frozen;
      drawOther(field);
    }
    // The general error goes once a newer answer came and it no longer says something true.
    if (refusedAt && goodCards() > refusedAt.from && ((refusedAt.kind === "unknown" && !waiting()) || (refusedAt.kind === "conflict" && !changed().length))) problem("", null);
    const typing = mine.length > 0 || !!hooks.extra;
    setText(summary, setupWords(next, state.notSetUp));
    here.hidden = !typing;
    here.setAttribute("aria-label", `Change ${next.name} here`);
    server.setAttribute("aria-label", `${next.name}: set on the server`);
    // Only the button goes: the words beside it also say what happened to a token (gitSetup.ts).
    save.hidden = mine.length === 0;
    server.hidden = rest.length === 0;
    halves.hidden = !typing && !rest.length;
    halves.dataset.cols = typing && rest.length ? "2" : "1";
    nothing.hidden = typing || !rest.length;
    setText(nothing, rest.some((field) => sourceOf(field) === "env") ? NOTHING_TO_TYPE : NOTHING_SET);
    paused.hidden = !(state.frozen && mine.length > 0);
    drawSave();
    if (!held || document.activeElement === held) return;
    if (held.isConnected && !(held as HTMLButtonElement).disabled && !held.closest("[hidden]")) held.focus({ preventScroll: true });
    else {
      const free = (selector: string) => [...node.querySelectorAll<HTMLElement>(selector)].find((item) => !item.matches(":disabled") && !item.closest("[hidden]"));
      (free(".cs-fields :is(input, textarea)") ?? free("button"))?.focus({ preventScroll: true });
    }
  }

  async function saveValues(only?: Record<string, null>): Promise<void> {
    const answer = getCards();
    if (!answer || !row || saving || state.frozen) return;
    const values: Record<string, string | null> =
      only ??
      Object.fromEntries(
        changed().map((field) => {
          const draft = drafts.get(field.env)!.value;
          return [field.env, field.kind !== "bool" && draft.trim() === "" ? null : draft];
        }),
      );
    const envs = Object.keys(values);
    if (!envs.length) return;
    if (!hooks.begin()) {
      say("Another change is still being saved. Try again in a moment.");
      return;
    }
    const sent = new Map(envs.map((env) => [env, drafts.get(env)?.value]));
    sending = new Map(envs.map((env) => [env, values[env] ?? ""]));
    const asking = askCards();
    const from = document.activeElement;
    saving = true;
    said = "";
    drawDropped([]);
    for (const env of ["", ...envs]) problem(env, null);
    drawSave();
    try {
      const next = await withTimeout(setCardSettings(context, { id, values, revision: answer.revision }));
      // Only what was sent is dropped: a value typed over it meanwhile is a new change, over the value just saved.
      settle(next, sent);
      said = "Saved.";
      setCards(next, asking);
    } catch (error) {
      const current = conflictAnswer(error);
      if (current) {
        sending = null;
        setCards(current, asking);
        problem("", "This changed elsewhere. The page now shows what is saved; your typing is kept.", "conflict");
      } else if (saidNo(error)) {
        const message = describeError(error);
        const about = [...row.fields].sort((a, b) => b.env.length - a.env.length).find((field) => message.startsWith(`${field.env} `));
        // The server names the variable; a person sees the label beside the box.
        problem(about && envs.includes(about.env) ? about.env : "", about ? `${about.label}${message.slice(about.env.length)}` : message);
      } else if (await reread()) {
        problem("", `No clear answer (${describeError(error)}). The page now shows what the server holds; your typing is kept.`, "conflict");
      } else {
        unsure = { from: askCards(), values: new Map([...(unsure?.values ?? []), ...sending!]) };
        problem("", `It is not known whether this was saved (${describeError(error)}). Your typing is kept. The page checks again by itself.`, "unknown");
      }
    } finally {
      saving = false;
      sending = null;
      hooks.end();
      hooks.onEdit();
      drawSave();
      // Save goes quiet and Clear goes away: the focus moves to the field they were about.
      const lost = from instanceof HTMLElement && node.contains(from) && (!from.isConnected || (from as HTMLButtonElement).disabled);
      if (lost && (document.activeElement === from || document.activeElement === document.body)) parts.get(envs[0]!)?.input?.focus({ preventScroll: true });
    }
  }

  /**
   * Before *answer* is taken: a draft the save sent (*sent*, when it is known to have landed) goes, and one typed
   * since then starts from what this page itself saved.
   */
  function settle(answer: CardsAnswer, sent?: Map<string, string | undefined>): void {
    for (const [env, value] of sent ?? []) if (drafts.get(env)?.value === value) drafts.delete(env);
    rebase(answer.cards.find((card) => card.id === id)?.fields ?? [], sending, !!sent);
    sending = null;
  }

  /**
   * A value held now that this page itself sent (all of them when they *landed*) is nobody else's change, and a draft
   * that still says what was sent is saved.
   */
  function rebase(fields: CardField[], values: Map<string, string> | null, landed = false): void {
    for (const [env, value] of values ?? []) {
      const draft = drafts.get(env);
      const field = fields.find((item) => item.env === env);
      const held = !!field && sameValue(originalOf(field), value);
      // Only when the value moved: one that differs from the old in upper and lower case alone may not have landed.
      if (field && held && draft?.value === value && originalOf(field) !== draft.base) drafts.delete(env);
      else if (draft && field && (landed || held)) draft.base = originalOf(field);
    }
  }

  /** After an answer that never came: what does the server hold now? False when that cannot be read either. */
  async function reread(): Promise<boolean> {
    const asking = askCards();
    try {
      const held = await withTimeout(fetchCards(context));
      // Its card file cannot be read: these are defaults, so the save is still not known.
      if (!held.state_ok) {
        setCards(held, asking);
        return false;
      }
      settle(held);
      setCards(held, asking);
      return true;
    } catch {
      return false;
    }
  }

  function leave(): void {
    clearRefusal();
    say("");
  }

  return { node, update, unsaved: () => changed().length, waiting, leave, say };
}
