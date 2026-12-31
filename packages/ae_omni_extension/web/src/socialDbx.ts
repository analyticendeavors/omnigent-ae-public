/**
 * DBX Tracker (2026-12-05): the button and chips for a Databricks-topic upload that has aired.
 * The Social card's rows and the Needs you row share them; the server decides match, live and
 * state (`slot.dbx`), and a tap only queues the submit the box's worker sends.
 */
import { type SocialDbx } from "./api";
import { button, el } from "./dom";
import { sendIcon } from "./icons";

export const DBX_LABEL = "DBX Tracker";
export const DBX_TITLE = "Send this to the Databricks MVP Content Tracker";

/** The button shows while the video has aired and is not queued or in the tracker yet. */
export const dbxWanted = (dbx?: SocialDbx | null): boolean =>
  Boolean(dbx?.live && (dbx.state === "none" || dbx.state === "failed"));

/** A primary "DBX Tracker" button; the dom helper disables it while *onClick* runs. */
export function dbxButton(onClick: () => Promise<void>): HTMLButtonElement {
  const node = button(DBX_LABEL, { kind: "primary", title: DBX_TITLE, onClick });
  node.classList.add("dbx-btn");
  node.prepend(sendIcon());
  return node;
}

/** The state chip of an aired video: queued, in the tracker, or failed (its error as the tooltip). */
export function dbxChip(dbx?: SocialDbx | null): HTMLElement | null {
  if (!dbx?.live) return null;
  if (dbx.state === "queued") return el("span", { class: "social-chip" }, "DBX queued");
  if (dbx.state === "done") return el("span", { class: "social-chip chip-ok" }, "In DBX Tracker");
  if (dbx.state === "failed") {
    // The reason is in the label too, since a title is not read by every screen reader.
    const label = dbx.error ? `Tracker failed: ${dbx.error}` : undefined;
    return el("span", { class: "social-chip chip-warn", title: dbx.error || undefined, "aria-label": label }, "Tracker failed");
  }
  return null;
}
