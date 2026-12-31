// Quick thanks (2026-12-15, the owner's vote, option 3A): every comment with no question in one
// ticked list, each with its own short line, sent with one press and taken back with one Undo.
// It replaced one card and one press per comment.
//
// The list is fixed when it opens: a comment that arrives later stays on its card, so nothing is
// ever sent that was not on screen. A comment that stops being open leaves the list. Rows are
// built once and kept, so a read never touches a line being typed.

import type { ExtensionContext } from "@omnigent/extension-sdk";
import { cancelManySocialComments, describeError, saidNo, sendManySocialComments, type RefusedComment, type SocialComment } from "./api";
import { button, el, replaceChildren } from "./dom";
import { batches, blanksIn, linesRepeat, pickLines, repliesOf } from "./socialReplies";

const plural = (n: number, one: string, many: string) => `${n} ${n === 1 ? one : many}`;

export interface SentLine {
  id: string;
  text: string;
}

/** A line the server accepted, and when its undo window closes (null: nothing left to undo). */
export interface QueuedLine extends SentLine {
  until: string | null;
}

/** What a fresh read says about sends whose answer was lost: the ones that went out, with their
 *  undo windows, and the ones it cannot tell (the list could not be read, or was cut). */
export interface Landed {
  out: Map<string, string | null>;
  unsure: Set<string>;
}

interface Row {
  item: SocialComment;
  ticked: boolean;
  text: string;
  /** The line the row opened with. */
  first: string;
  /** The line as the comment's own reply box has it. */
  kept: string;
  error: string | null;
  node: HTMLElement;
  draw: () => void;
}

export interface QuickHost {
  context: ExtensionContext;
  meta: (item: SocialComment) => HTMLElement;
  said: (item: SocialComment) => HTMLElement;
  /** The words already typed into this comment's card, if any. */
  typed: (id: string) => string | null;
  /** *text*, written in the list from the line *was*, goes into the comment's own reply box. */
  keep: (id: string, was: string, text: string) => void;
  /** Read the list again after a call that gave no answer: which of *ids* went out after all. */
  check: (ids: string[]) => Promise<Landed>;
  /** Replies went out; the request left at *start* on the page's clock (see undoLeft). */
  sent: (lines: QueuedLine[], start: number) => Promise<void>;
  closed: () => void;
  say: (text: string) => void;
}

export interface QuickThanks {
  node: HTMLElement;
  open: (items: SocialComment[], only?: SentLine[]) => void;
  close: () => void;
  isOpen: () => boolean;
  /** Its replies are being sent: closing it now would lose the reasons of any that are refused. */
  sending: () => boolean;
  /** A read arrived: rows whose comment is no longer open leave. */
  sync: (items: SocialComment[]) => void;
  /** True when *id* has a line changed in the list. */
  edited: (id: string) => boolean;
}

/** The comments Quick thanks can take now. A server without `quick` has none. A comment whose
 *  replies leave a blank to fill in is answered on its own card, whatever the server says. */
export const quickItems = (items: SocialComment[]): SocialComment[] =>
  items.filter((item) => {
    const replies = repliesOf(item);
    return item.quick === true && !item.needs && (item.state === "open" || item.state === "error") && replies.length > 0 && !replies.some((text) => blanksIn(text).length);
  });

/** Send every line, 100 a call. A call that fails loses its own lines and no others: *lost* has
 *  them with the reason, since the server may have queued them before the answer went missing. */
export async function sendLines(context: ExtensionContext, lines: SentLine[]): Promise<{ sent: QueuedLine[]; refused: RefusedComment[]; lost: RefusedComment[] }> {
  const answers = await Promise.all(
    batches(lines).map(async (batch) => {
      try {
        const answer = await sendManySocialComments(context, batch);
        const sent = new Set(answer.sent);
        return { sent: batch.filter((line) => sent.has(line.id)).map((line) => ({ ...line, until: answer.hold_until })), refused: answer.refused, lost: [] };
      } catch (error) {
        // A server that said no queued nothing; only an answer that never came is in doubt.
        if (saidNo(error)) return { sent: [], refused: batch.map(({ id }) => ({ id, error: `Not sent (${describeError(error)})` })), lost: [] };
        return { sent: [], refused: [], lost: batch.map(({ id }) => ({ id, error: describeError(error) })) };
      }
    }),
  );
  return { sent: answers.flatMap((a) => a.sent), refused: answers.flatMap((a) => a.refused), lost: answers.flatMap((a) => a.lost) };
}

/** Take back *ids*, 100 a call. *refused* are the server's (it is too late for those); a call that
 *  fails puts its own ids in *failed* and no others. */
export async function cancelLines(context: ExtensionContext, ids: string[]): Promise<{ cancelled: string[]; refused: RefusedComment[]; failed: RefusedComment[] }> {
  const answers = await Promise.all(
    batches(ids).map(async (batch) => {
      try {
        const { cancelled, refused } = await cancelManySocialComments(context, batch);
        return { cancelled, refused, failed: [] };
      } catch (error) {
        return { cancelled: [], refused: [], failed: batch.map((id) => ({ id, error: describeError(error) })) };
      }
    }),
  );
  return { cancelled: answers.flatMap((a) => a.cancelled), refused: answers.flatMap((a) => a.refused), failed: answers.flatMap((a) => a.failed) };
}

export function quickThanks(host: QuickHost): QuickThanks {
  let rows: Row[] = [];
  let isOpen = false;
  let sending = false;
  const title = el("b", { tabindex: "-1" }, "Quick thanks");
  const count = el("span", {});
  const list = el("div", { class: "ytq-rows", role: "list" });
  const note = el("span", { class: "ytq-note" });
  const send = button("Send", { kind: "primary", onClick: () => sendAll() });
  const cancel = button("Cancel", { title: "Close this list; nothing is sent", onClick: () => close() });
  // Empty while closed: a hidden Cancel would be one more button on a page that has others.
  const parts = [el("div", { class: "ytq-head" }, title, count), list, el("div", { class: "ytq-foot" }, send, cancel, note)];
  const node = el("section", { class: "ytq", "aria-label": "Quick thanks" });
  node.hidden = true;

  const ticked = () => rows.filter((row) => row.ticked);

  function drawFoot(): void {
    const on = ticked();
    const off = rows.length - on.length;
    const empty = on.filter((row) => !row.text.trim()).length;
    count.textContent = `${plural(rows.length, "comment", "comments")} with no question`;
    send.textContent = sending ? `Sending ${on.length}` : `Send ${on.length}`;
    send.title = "Send every ticked line; you have 5 seconds to undo";
    send.disabled = sending || !on.length || empty > 0;
    cancel.disabled = sending;
    if (empty) note.textContent = `${plural(empty, "ticked line is", "ticked lines are")} empty: write one or untick it`;
    else if (off) note.textContent = off === 1 ? "The unticked one stays on its card" : `The ${off} unticked stay on their cards`;
    else if (linesRepeat(on.map((row) => row.text))) note.textContent = "Some lines repeat";
    else if (on.some((row) => row.text !== row.first)) note.textContent = "Each line is different";
    else note.textContent = "Each line is different, and goes through the Humanizer";
  }

  function buildRow(item: SocialComment, text: string): Row {
    const who = item.author || "(no name)";
    const tick = el("input", { type: "checkbox", class: "ytq-tick", "aria-label": `Send to ${who}` });
    const area = el("textarea", { class: "ytc-text-in", rows: "1", maxlength: "2000", "aria-label": `Line to ${who}`, placeholder: "Write the line" });
    const grow = el("div", { class: "ytc-grow" }, area);
    const change = el("button", { type: "button", class: "linkish ytq-change", "aria-label": `Change the line to ${who}` }, "Change");
    const error = el("p", { class: "ytq-error", role: "alert" });
    const row: Row = {
      item,
      ticked: true,
      text,
      first: text,
      kept: text,
      error: null,
      node: el("div", { class: "ytq-row", role: "listitem", "data-quick": item.id }),
      draw: () => {
        tick.checked = row.ticked;
        tick.disabled = sending;
        area.disabled = sending;
        change.disabled = sending;
        if (area.value !== row.text) area.value = row.text;
        grow.dataset.value = row.text;
        row.node.classList.toggle("is-off", !row.ticked);
        error.hidden = !row.error;
        error.textContent = row.error ?? "";
      },
    };
    tick.addEventListener("change", () => {
      row.ticked = tick.checked;
      row.draw();
      drawFoot();
    });
    area.addEventListener("input", () => {
      row.text = area.value;
      row.draw();
      drawFoot();
    });
    change.addEventListener("click", () => {
      area.focus();
      area.setSelectionRange(area.value.length, area.value.length);
    });
    row.node.append(
      el("label", { class: "ytq-tickbox" }, tick),
      el("div", { class: "ytq-said" }, host.meta(item), host.said(item)),
      el("div", { class: "ytq-line" }, grow),
      change,
      error,
    );
    row.draw();
    return row;
  }

  function redraw(): void {
    for (const row of rows) row.draw();
    drawFoot();
  }

  function open(items: SocialComment[], only?: SentLine[]): void {
    const back = only ? new Map(only.map((line) => [line.id, line.text])) : null;
    const mine = quickItems(items).filter((item) => !back || back.has(item.id));
    if (!mine.length) return;
    const lines = pickLines(mine.map((item) => ({ id: item.id, replies: repliesOf(item) })));
    rows = mine.map((item) => buildRow(item, back?.get(item.id) ?? host.typed(item.id) ?? lines.get(item.id) ?? ""));
    replaceChildren(list, rows.map((row) => row.node));
    replaceChildren(node, parts);
    isOpen = true;
    node.hidden = false;
    drawFoot();
  }

  /** A changed line outlives its row: it goes into the comment's own box, where a reply that fails
   *  after it was sent finds it too (review round 1). */
  function writeBack(row: Row): void {
    const text = row.text.trim();
    if (!text || row.text === row.kept) return;
    host.keep(row.item.id, row.kept, text);
    row.kept = text;
  }

  function close(): void {
    if (!isOpen) return;
    isOpen = false;
    rows.forEach(writeBack);
    rows = [];
    node.hidden = true;
    replaceChildren(list, []);
    replaceChildren(node, []);
    host.closed();
  }

  function drop(gone: (row: Row) => boolean): void {
    for (const row of rows) {
      if (!gone(row)) continue;
      writeBack(row);
      row.node.remove();
    }
    rows = rows.filter((row) => !gone(row));
  }

  function sync(items: SocialComment[]): void {
    if (!isOpen || sending) return;
    const open = new Set(items.filter((item) => item.state === "open" || item.state === "error").map((item) => item.id));
    drop((row) => !open.has(row.item.id));
    if (rows.length) drawFoot();
    else close();
  }

  async function sendAll(): Promise<void> {
    const lines = ticked().map((row) => ({ id: row.item.id, text: row.text.trim() }));
    if (sending || !lines.length) return;
    sending = true;
    redraw();
    const start = performance.now();
    const { sent, refused, lost } = await sendLines(host.context, lines);
    const why = new Map(refused.map(({ id, error }) => [id, error]));
    if (lost.length) {
      const landed = await host.check(lost.map(({ id }) => id));
      const words = new Map(lines.map((line) => [line.id, line.text]));
      for (const { id, error } of lost) {
        if (landed.out.has(id)) sent.push({ id, text: words.get(id)!, until: landed.out.get(id)! });
        else if (landed.unsure.has(id)) why.set(id, `No answer (${error}), so this may have gone out. Sending it again is safe: a reply already on its way is refused.`);
        else why.set(id, `Not sent (${error})`);
      }
    }
    sending = false;
    const gone = new Set(sent.map(({ id }) => id));
    for (const row of rows) row.error = why.get(row.item.id) ?? null;
    drop((row) => gone.has(row.item.id));
    redraw();
    if (why.size) host.say(`${plural(why.size, "reply is", "replies are")} still in the list; the reason is on each`);
    // Unticked comments go back to their cards; only a refused one keeps the list open.
    else close();
    await host.sent(sent, start);
    // The button helper turns the pressed button back on after this: settle it once more.
    if (isOpen) setTimeout(drawFoot, 0);
  }

  return { node, open, close, isOpen: () => isOpen, sending: () => sending, sync, edited: (id) => rows.some((row) => row.item.id === id && row.text !== row.kept && !!row.text.trim()) };
}
