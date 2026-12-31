// "Draft it for me" on the open post (2026-12-21, moved out of post.ts): the request's line, and the poll that reads
// the post again while the box has the request.

import type { ExtensionContext } from "@omnigent/extension-sdk";
import { cancelSocialDraft, type SocialSlotDetail } from "../api";
import { el, replaceChildren } from "../dom";
import { withTimeout } from "../requestTimeout";
import type { PostSaver } from "./postSave";
import { activeRequest, askedWhole, cancelFailed, DRAFT_POLL_MS, isGone, requestLine, retryNote } from "./postText";

export interface RequestHooks {
  context: ExtensionContext;
  slot: SocialSlotDetail;
  saver: PostSaver;
  tz: string;
  /** The box listens now, so a queued draft starts at once. */
  atOnce: () => boolean;
  /** This drawing is still the one on screen. */
  live: () => boolean;
  /** Ask the box again, from the same topic. */
  again: (topic: string, pictures: boolean) => Promise<void>;
  /** The request was cancelled: read the calendar and the post again. */
  cancelled: () => Promise<void>;
  failed: (message: string) => void;
  /** The post is not there any more. */
  gone: () => void;
  /** The request moved on. *redraw*: the text on screen is no longer the one the saver holds. */
  moved: (next: SocialSlotDetail, redraw: boolean) => void;
  press: (key: string, label: string, title: string, onClick: () => void | Promise<void>) => HTMLButtonElement;
}

export interface RequestLine {
  node: HTMLElement;
  stop: () => void;
}

/** While the box has the request typed text waits for Save now: the box's draft may be about to land. */
const HOLD = "draft";

export function buildRequest(hooks: RequestHooks): RequestLine {
  const { context, slot, saver, live } = hooks;
  const node = el("p", { class: "sv-ed-req", role: "status" });
  let timer: ReturnType<typeof setTimeout> | null = null;
  let polling = false;
  const stop = () => {
    polling = false;
    if (timer !== null) clearTimeout(timer);
    timer = null;
  };

  const draw = () => {
    if (slot.state === "planned" && activeRequest(slot)) saver.hold(HOLD);
    else saver.release(HOLD);
    const line = slot.state !== "planned" ? null : requestLine(slot, hooks.tz, hooks.atOnce());
    node.hidden = !line;
    if (!line) return replaceChildren(node, []);
    node.className = `sv-ed-req${line.tone === "error" ? " is-error" : ""}`;
    const cancel = async () => {
      try {
        await withTimeout(cancelSocialDraft(context, slot.id));
      } catch (error) {
        return hooks.failed(cancelFailed(error));
      }
      stop();
      await hooks.cancelled();
    };
    const req = slot.draft_request;
    const action =
      line.action === "cancel"
        ? hooks.press("cancel-draft", "Cancel", "Stop this request; the post stays planned with no text", cancel)
        : line.action === "retry" && req
          ? hooks.press("retry-draft", "Try again", askedWhole(slot) ? "Ask the box again with the same idea, pictures and picture choice" : "Ask the box to draft this post again from the same topic", () => hooks.again(req.topic, req.pictures ?? false))
          : null;
    const note = retryNote(slot);
    replaceChildren(node, [el("span", {}, line.text), action, note ? el("span", { class: "st-req-note", tabindex: "0", role: "group", "aria-label": "Your idea" }, note) : null]);
  };

  const poll = () => {
    if (!polling) return;
    timer = setTimeout(async () => {
      timer = null;
      if (!polling || !live()) return;
      const shown = saver.box;
      let next: SocialSlotDetail;
      try {
        next = await saver.read();
      } catch (error) {
        if (isGone(error)) return live() ? hooks.gone() : undefined;
        return poll(); // a missed read is tried again on the next tick
      }
      if (!polling || !live()) return;
      // Text that arrived is drawn; the box being typed in is left alone.
      const arrived = saver.box !== shown && saver.box === next.draft?.text;
      if (!arrived && next.draft_request?.state === slot.draft_request?.state && activeRequest(next)) return poll();
      stop();
      const redraw = arrived || (!slot.draft && !saver.unsaved);
      if (!redraw) {
        slot.draft_request = next.draft_request;
        draw();
        if (activeRequest(next)) {
          polling = true;
          poll();
        }
      }
      hooks.moved(next, redraw);
    }, DRAFT_POLL_MS);
  };

  draw();
  if (activeRequest(slot) && slot.state === "planned") {
    polling = true;
    poll();
  }
  return { node, stop };
}
