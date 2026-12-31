// The "Before you post" strip (2026-11-29). The server builds the steps (`collab_steps` on the
// post's detail); this only draws them. Every LinkedIn Short shows the video file and the first
// comment (2026-11-30), plus the collaborator to add when its title holds a collaborator word; a
// matching long video or livestream shows only the Collaborators row. The card never posts or
// touches LinkedIn: each button copies or opens.

import type { ExtensionContext } from "@omnigent/extension-sdk";
import type { SocialCollabSteps } from "./api";
import { el } from "./dom";
import { usersIcon } from "./icons";
import { copyText } from "./lot";

export const STRIP_HEADING = "Before you post";
export const NOT_ARCHIVED = "Not archived yet";
export const LINK_CANNOT_OPEN = "This link cannot open here. Tap Copy link, then open it in a browser.";
const GET_NAME = "Get the LinkedIn video file";
const COPY_LINK_NAME = "Copy the video file link";
export const LINK_OPENED = "Sent to your browser. Save the video there. If no tab opened, tap Copy link.";
export const LINK_COPIED = "Link copied. Open it in a browser to download.";
export const DRAFT_HAS_LINK = "The draft still has the YouTube link. Remove it before posting.";
export const VISUAL_HINT = "The video file goes with this post, not a picture.";

export const CLOSING_LINE = "You can open this diagram and build your own. The link is in the first comment.";
export const diagramComment = (url: string): string => `Open this diagram and build your own: ${url}`;
export const COPY_DIAGRAM_HINT = "Copy this line, then paste it as the first comment under your post";
export const ADD_CLOSING_HINT = "Add this line to the end of the draft and save it";
export const CLOSING_TOO_LONG = "The closing line does not fit in the post. Shorten the text, then add it again.";

/** The draft with the closing line after a blank line, or as it is when it already has the line. */
export function withClosingLine(text: string): string {
  if (text.includes(CLOSING_LINE)) return text;
  const body = text.trimEnd();
  return body ? `${body}\n\n${CLOSING_LINE}` : CLOSING_LINE;
}

/** What the two diagram rows need. */
export interface DiagramRows {
  url: string;
  /** The draft text now; null when there is no draft to add to. */
  draft: string | null;
  add: () => Promise<void>;
}

type Say = (text: string, tone: "error" | "info" | "ok") => void;

function line(key: string, value: string, label: string, aria: string, onTap: (b: HTMLButtonElement) => void, disabled = false) {
  const tap = el("button", { type: "button", class: "btn cx-b", "aria-label": aria, disabled }, label);
  tap.addEventListener("click", () => {
    if (!tap.disabled) onTap(tap);
  });
  return el("li", {}, el("span", { class: "cx-k" }, key), el("span", { class: value.includes("\n") ? "cx-v cx-all" : "cx-v", title: value }, value), tap);
}

/**
 * The strip for *steps* and the chosen picture's *diagram* link, or null when the post has neither. Every copy runs inside the tap: the
 * selection copy in `copyText` is synchronous, so it lands before any host call.
 */
export function collabStrip(
  steps: SocialCollabSteps | undefined,
  context: ExtensionContext,
  say: Say,
  diagram?: DiagramRows,
): HTMLElement | null {
  if (!steps && !diagram) return null;
  const rows: HTMLElement[] = [];
  if (steps?.video) {
    const { name, url } = steps.video;
    // Two taps on a phone: a copy made after an awaited refusal falls outside the tap and fails
    // there, so the first tap only opens, and the second (label "Copy link") copies inside the tap.
    let copyMode = false;
    rows.push(
      line("Video", url ? (name ?? "LinkedIn video file") : NOT_ARCHIVED, "Get the file", GET_NAME, (tap) => {
        if (!url) return;
        if (copyMode) {
          void copyText(url).then((ok) => say(ok ? LINK_COPIED : "The clipboard refused the copy. Select the link and copy it.", ok ? "info" : "error"));
          return;
        }
        // The desktop shell resolves even when no browser launched, so a success also offers the copy.
        const toCopy = (text: string) => {
          copyMode = true;
          tap.textContent = "Copy link";
          tap.setAttribute("aria-label", COPY_LINK_NAME);
          say(text, "info");
        };
        const refused = () => toCopy(LINK_CANNOT_OPEN);
        let opening: Promise<unknown>;
        try {
          opening = Promise.resolve(context.navigation.openExternal(url));
        } catch {
          refused();
          return;
        }
        void opening.then(() => toCopy(LINK_OPENED), refused);
      }, !url),
    );
  }
  const page = steps?.page;
  if (page) {
    rows.push(
      line("Collaborators", page, "Copy name", "Copy the collaborator page name", () => {
        void copyText(page).then((ok) => say(ok ? `Copied ${page}.` : "The clipboard refused the copy. Select the name and copy it.", ok ? "ok" : "error"));
      }),
    );
  }
  if (steps?.first_comment) {
    const text = steps.first_comment.text;
    rows.push(
      line("First comment", text, "Copy", "Copy the first comment", () => {
        void copyText(text).then((ok) => say(ok ? "Copied the first comment." : "The clipboard refused the copy. Select the comment and copy it.", ok ? "ok" : "error"));
      }),
    );
  }
  if (diagram) {
    const comment = diagramComment(diagram.url);
    const copy = line("First comment", comment, "Copy", "Copy the first comment with the diagram link", () => {
      void copyText(comment).then((ok) => say(ok ? "Copied the first comment." : "The clipboard refused the copy. Select the comment and copy it.", ok ? "ok" : "error"));
    });
    const add = line("Closing line", CLOSING_LINE, "Add to post", "Add the closing line to the post", (tap) => {
      tap.disabled = true; // one save at a time
      void diagram.add().finally(() => {
        // The editor's live check may have settled it already; a failed save keeps what it set.
        if (tap.dataset.has !== "1") tap.disabled = false;
      });
    }, diagram.draft === null);
    const copyTap = copy.querySelector("button") as HTMLButtonElement;
    copyTap.title = COPY_DIAGRAM_HINT;
    const addTap = add.querySelector("button") as HTMLButtonElement;
    addTap.title = ADD_CLOSING_HINT;
    addTap.classList.add("cx-add");
    rows.push(copy, add);
  }
  const box = el(
    "div",
    { class: "sv-banner cx-steps", role: "group", "aria-label": STRIP_HEADING },
    el("div", { class: "cx-h" }, usersIcon(), el("b", {}, STRIP_HEADING), steps?.word ? el("span", { class: "meta" }, `${steps.word} post`) : ""),
    el("ol", { class: "cx-list" }, ...rows),
  );
  if (steps?.video) {
    const warn = el("p", { class: "social-warn warn-warn cx-link-warn" }, DRAFT_HAS_LINK);
    warn.hidden = !steps.draft_has_link;
    box.appendChild(warn);
  }
  if (diagram && diagram.draft !== null) followClosingLine(box, diagram.draft);
  return box;
}

/** "Add to post" is off while the text already has the closing line. */
function followClosingLine(strip: HTMLElement | null, text: string): void {
  const add = strip?.querySelector<HTMLButtonElement>(".cx-add");
  if (!add) return;
  const has = text.includes(CLOSING_LINE);
  add.disabled = has;
  add.dataset.has = has ? "1" : "";
}
