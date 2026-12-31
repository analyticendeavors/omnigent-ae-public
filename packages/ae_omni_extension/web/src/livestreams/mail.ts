// One stream's emails with its guest (2026-12-21, split from detail.ts for the streams screen): a quiet column,
// newest first. A closed email is its day and two lines of its text; a click opens it in place, one at a time, with
// its subject, the full text and Copy link. Who wrote it is not said: the pipeline marks an email as the guest's only
// when it came from their exact address, so one from a colleague of theirs would read as ours. The pipeline's
// written summary often lists every email again, so it waits closed beside the heading. Every string of a guest's is set as text, and an Outlook
// link is offered as Copy link only, because the host opens no Outlook address (review round 1, 2026-12-11).

import { el } from "../dom";
import { chevronRightIcon, copyIcon } from "../icons";
import { dayText, type EmailMessage, longDayText, safeHref, type SlotDetail, summaryBlocks } from "./model";

/** The emails' own state: the open one, the summary, and how many show. */
export interface MailState {
  /** The open email's key (messageKeys), or null. */
  openMsg: string | null;
  sumOpen: boolean;
  /** Every email shows (Show N older was pressed). */
  all: boolean;
  /** Emails shown before Show N older. */
  limit: number;
}

export interface MailHooks {
  copy(text: string, what: string, html?: string): void;
  /** Open the email *id* (closing any other), or close it when it is the open one. */
  toggleMsg(id: string): void;
  showOlder(): void;
  toggleSummary(): void;
}

/** Emails shown before "Show N older": seven, as drawn, and four on a phone; always as far as the open one. */
export const MAIL_ROWS = 7;
export const MAIL_ROWS_PHONE = 4;

/** The id of an email's full text, which its line's aria-controls names; *id* is its messageKeys entry. */
export const messageId = (key: string, id: string): string => `ls-msg-${key}-${id}`;

/**
 * A key per email that survives a refresh (review round 1, 2026-12-11), so a new email at the top never opens the
 * one under it. The key is the Outlook link when there is one, else the time, direction and subject, hashed to a
 * short token; a repeat gets a count.
 */
export function messageKeys(messages: readonly EmailMessage[]): string[] {
  const seen = new Map<string, number>();
  return messages.map((message) => {
    const source = message.web_link || `${message.at}|${message.direction}|${message.subject}`;
    let hash = 5381;
    for (let i = 0; i < source.length; i++) hash = ((hash * 33) ^ source.charCodeAt(i)) >>> 0;
    const base = `m${hash.toString(36)}`;
    const count = seen.get(base) ?? 0;
    seen.set(base, count + 1);
    return count ? `${base}-${count}` : base;
  });
}

const headIdOf = (key: string): string => `ls-mail-h-${key}`;

/** The column while the stream is being read, or after that read failed (*failed*). */
export function mailWaiting(key: string, failed: boolean): HTMLElement {
  return el(
    "section",
    { class: "ls-mail", "aria-labelledby": headIdOf(key) },
    el("h4", { class: "ls-lab", id: headIdOf(key) }, "Emails"),
    el("p", { class: "ls-mail-p" }, failed ? "Could not read the emails." : "Reading the emails..."),
  );
}

export function renderMail(detail: SlotDetail, mail: MailState, hooks: MailHooks): HTMLElement {
  const email = detail.email ?? { summary: null, last_reply_at: null, messages: [], clipped: 0 };
  const messages = email.messages ?? [];
  const clipped = Math.max(0, email.clipped || 0);
  const total = messages.length + clipped;
  const headId = headIdOf(detail.key);

  const blocks = summaryBlocks(email.summary);
  const sumId = `ls-mail-sum-${detail.key}`;
  let sumToggle: HTMLElement | null = null;
  let summary: HTMLElement | null = null;
  if (blocks.length) {
    sumToggle = el(
      "button",
      { type: "button", class: "ls-link ls-sumtoggle", "aria-expanded": String(mail.sumOpen), "aria-controls": sumId, "data-fk": "mail:summary" },
      chevronRightIcon(14),
      "Summary",
    );
    sumToggle.addEventListener("click", () => hooks.toggleSummary());
    summary = el(
      "div",
      { class: "ls-mail-sum", id: sumId, hidden: !mail.sumOpen },
      ...blocks.map((block) =>
        block.kind === "p" ? el("p", { class: "ls-mail-p" }, block.text) : el("ul", { class: "ls-mail-ul" }, ...block.items.map((item) => el("li", {}, item))),
      ),
    );
  }

  const keys = messageKeys(messages);
  const openAt = mail.openMsg === null ? -1 : keys.indexOf(mail.openMsg);
  const shown = messages.slice(0, mail.all ? messages.length : Math.max(mail.limit, openAt + 1));
  const lines = shown.map((message, i) => {
    const id = keys[i] as string;
    const open = mail.openMsg === id;
    const fullId = messageId(detail.key, id);
    const text = message.preview || "No preview text.";
    const line = el(
      "button",
      { type: "button", class: "ls-msg-line", "aria-expanded": String(open), "aria-controls": fullId, "data-fk": `msg:${id}`, title: message.subject || undefined },
      el("b", { class: "ls-msg-when" }, longDayText(message.at)),
      el("span", { class: open ? "ls-msg-subj" : "ls-msg-prev" }, open ? message.subject || "(no subject)" : text),
    );
    line.addEventListener("click", () => hooks.toggleMsg(id));
    const href = safeHref(message.web_link);
    let link: HTMLElement | null = null;
    if (href) {
      link = el("button", { type: "button", class: "btn btn-quiet ls-btn", "data-fk": `mail:${id}`, title: "Copy the email's Outlook address" }, copyIcon(), "Copy link");
      link.addEventListener("click", () => hooks.copy(href, "Outlook link"));
    }
    return el("li", { class: "ls-msg" }, line, el("div", { class: "ls-msg-full", id: fullId, hidden: !open }, el("p", { class: "ls-msg-text" }, text), link));
  });

  const older = messages.length - shown.length;
  let more: HTMLElement | null = null;
  if (older > 0) {
    more = el("button", { type: "button", class: "ls-link", "data-fk": "mail:older" }, `Show ${older} older`);
    more.addEventListener("click", () => hooks.showOlder());
  }
  // Said only when neither the summary nor an email of the guest's own that shows does.
  const replied = blocks.length || shown.some((message) => message.direction === "in") ? "" : dayText(email.last_reply_at);
  return el(
    "section",
    { class: "ls-mail", "aria-labelledby": headId },
    el("div", { class: "ls-mail-top" }, el("h4", { class: "ls-lab", id: headId }, `Emails, ${total}`), sumToggle),
    summary,
    replied ? el("p", { class: "ls-mail-p" }, `Last reply from guest: ${replied}.`) : null,
    messages.length ? el("ul", { class: "ls-msgs", "aria-label": "Emails, newest first" }, ...lines) : el("p", { class: "ls-mail-p" }, "No emails with the guest yet."),
    more,
    clipped ? el("p", { class: "ls-mail-p" }, `${clipped} older ${clipped === 1 ? "email" : "emails"} not shown.`) : null,
  );
}
