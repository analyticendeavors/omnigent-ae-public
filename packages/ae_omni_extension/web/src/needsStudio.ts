// Needs you rows from the YouTube Studio source (2026-12-10, the Shorts Related video tracker).
//
// One row per episode whose Shorts are ready to link, the moment the episode is public. The server builds every
// string: the title ("4 Shorts ready to link"), the meta ("AE · <episode title or id>") and the desktop prompt.
// The row's one action is Copy desktop prompt; the opened row also shows the prompt in a "Prompt preview" fold,
// as plain text in a <pre>, never as markup. There is no Open button: the host does not admit Studio links, so
// the prompt carries them as text.
//
// The prompt comes on the item (`prompt`). An item without one reads it from the Shorts tracker at the moment of
// the click, by the episode in the item's id (`studio:<episode id>`). The server sends the row with Dismiss as
// its only action (urgent, so it sits in Urgent now); this file adds Copy desktop prompt as the primary.

import type { AttentionItem } from "./api";
import { describeError, fetchShortsRelated } from "./api";
import type { Panel } from "./attention";
import { el } from "./dom";
import { chevronIcon, copyIcon } from "./icons";
import { copyText } from "./lot";
import { sayInRow } from "./rowMessages";
import { isOff, isVideoId } from "./shorts/model";

/** The prompt for a studio item: its own, else the tracker's for its episode, else null. */
export async function studioPrompt(p: Pick<Panel, "context">, item: AttentionItem): Promise<string | null> {
  if (typeof item.prompt === "string" && item.prompt) return item.prompt;
  const episode = studioEpisode(item);
  if (!episode) return null;
  const answer = await fetchShortsRelated(p.context);
  if (isOff(answer)) return null;
  return answer.episodes?.find((entry) => entry.id === episode)?.prompt ?? null;
}

/** The episode id in a studio item's id (`studio:<episode id>`), or null. */
export function studioEpisode(item: AttentionItem): string | null {
  const id = item.id.startsWith("studio:") ? item.id.slice("studio:".length) : "";
  return isVideoId(id) ? id : null;
}

/** How many Shorts the row covers: the item's `count`, else the server's own title ("4 Shorts ready to link"); null when neither says. */
export function studioCount(item: AttentionItem): number | null {
  if (typeof item.count === "number" && Number.isInteger(item.count) && item.count > 0) return item.count;
  const match = /^(\d+) Shorts? ready to link$/.exec(item.title ?? "");
  return match ? Number(match[1]) : null;
}

/** The words on the row's button: "Copy desktop prompt (4)" when the title says how many Shorts it covers. */
export const studioLabel = (item: AttentionItem): string => {
  const count = studioCount(item);
  return count ? `Copy desktop prompt (${count})` : "Copy desktop prompt";
};

/**
 * The row's Copy desktop prompt. *say* puts the result line in the row (the table's message line, held 30 s);
 * when the clipboard refuses, the line says so and the opened row's preview holds the text to select.
 */
export function studioCopyButton(
  p: Panel,
  item: AttentionItem,
  say: (text: string, kind: "error" | "info" | "ok") => void = (text, kind) => sayInRow(p, item.id, text, kind, p.root),
): HTMLButtonElement {
  const node = el("button", {
    type: "button",
    class: "btn btn-quiet nt-labelled attn-btn nt-studio-copy",
    title: "Copy the desktop prompt that links these Shorts in YouTube Studio",
    "data-focus": `${item.id}:copy`,
  });
  node.append(copyIcon(), el("span", { class: "nt-label" }, studioLabel(item)));
  node.addEventListener("click", () => {
    if (node.disabled) return;
    node.disabled = true;
    void (async () => {
      try {
        const prompt = await studioPrompt(p, item);
        if (!prompt) say("The prompt is not ready yet. Open the Shorts: Related video card on the Social tab.", "info");
        else if (await copyText(prompt)) say("Prompt copied. Paste it into Claude Code on the desktop.", "ok");
        else say("Could not copy here. Open the row and select the prompt preview to copy it.", "error");
      } catch (error) {
        say(`The prompt could not be read (${describeError(error)}). Try again.`, "error");
      } finally {
        node.disabled = false;
      }
    })();
  });
  return node;
}

/** The opened row's "Prompt preview" fold (open), or null when the item carries no prompt. */
export function studioPreview(item: AttentionItem): HTMLElement | null {
  if (typeof item.prompt !== "string" || !item.prompt) return null;
  const n = studioCount(item);
  const count = n ? ` · covers ${n === 1 ? "this Short" : `these ${n} Shorts`} only` : "";
  return el(
    "details",
    { class: "nt-studio-pv", open: true },
    el("summary", { class: "nt-studio-pvh" }, chevronIcon(), el("b", {}, "Prompt preview"), el("span", { class: "meta" }, count)),
    el("pre", { class: "nt-studio-pp" }, item.prompt),
  );
}
