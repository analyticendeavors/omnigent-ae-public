// The pictures pasted beside an idea (2026-12-22): the box looks at them while it drafts, they never go in the post.
// Each is made smaller here, then sent in parts (POST /social/ref-picture) as soon as it is added, so the draft
// button seldom waits. They belong to the idea, not to the screen: an upload goes on while New post is put away.

import type { ExtensionContext } from "@omnigent/extension-sdk";
import { describeError, uploadSocialRefPart } from "../api";
import { MAX_PICTURE_BYTES, sendParts } from "../socialComposer";

export const MAX_REFS = 3;
/** The server's longest side: more would only be sent to be thrown away. */
export const REF_SIDE = 1568;
/** A file over this is not opened: a phone's browser may fall over it. */
const MAX_FILE = 40 * 1024 * 1024;
/** The server drops a picture nobody used after 24 hours: an hour before that it is sent again. */
const STALE_MS = 23 * 3_600_000;

export interface RefPicture {
  name: string;
  /** The small copy, once it is made: what is shown and what is sent. */
  url: string | null;
  bytes: Uint8Array | null;
  state: "sending" | "ready" | "failed";
  /** Sent so far, 0 to 100. */
  pct: number;
  why: string;
  ref: string | null;
  at: number;
}

/** A JPEG of *file* with its longest side at most REF_SIDE, on white where it was see-through. */
export async function shrinkPicture(file: Blob): Promise<Blob> {
  const bitmap = await createImageBitmap(file);
  try {
    const scale = Math.min(1, REF_SIDE / Math.max(bitmap.width, bitmap.height));
    const canvas = document.createElement("canvas");
    canvas.width = Math.max(1, Math.round(bitmap.width * scale));
    canvas.height = Math.max(1, Math.round(bitmap.height * scale));
    const context = canvas.getContext("2d");
    if (!context) throw new Error("no canvas");
    context.fillStyle = "#ffffff";
    context.fillRect(0, 0, canvas.width, canvas.height);
    context.drawImage(bitmap, 0, 0, canvas.width, canvas.height);
    for (const quality of [0.88, 0.6]) {
      const blob = await new Promise<Blob | null>((done) => canvas.toBlob(done, "image/jpeg", quality));
      if (blob && blob.size <= MAX_PICTURE_BYTES) return blob;
    }
    throw new Error("too large");
  } finally {
    bitmap.close?.();
  }
}

export class RefPictures {
  list: RefPicture[] = [];
  /** The screen that shows them now. */
  onchange: (() => void) | null = null;
  private queue: Promise<unknown> = Promise.resolve();

  constructor(private context: ExtensionContext) {}

  get sending(): boolean {
    return this.list.some((p) => p.state === "sending");
  }
  get failed(): boolean {
    return this.list.some((p) => p.state === "failed");
  }
  get ids(): string[] {
    return this.list.flatMap((p) => (p.ref ? [p.ref] : []));
  }

  /** Take *files* in. Why some were left out, or null. */
  add(files: Iterable<File>): string | null {
    const said: string[] = [];
    const pictures = [...files].filter((f) => f.type.startsWith("image/") || said.push("Only pictures go here.") < 0);
    let over = 0;
    for (const file of pictures) {
      if (this.list.length >= MAX_REFS) over++;
      else if (file.size > MAX_FILE) said.push(`${file.name || "That picture"} is ${Math.round(file.size / 1048576)} MB; the limit is 40 MB.`);
      else this.take(file);
    }
    if (over) said.push(`At most ${MAX_REFS} pictures, so ${over} ${over === 1 ? "was" : "were"} left out.`);
    this.onchange?.();
    return said.length ? [...new Set(said)].join(" ") : null;
  }

  private take(file: File): void {
    const picture: RefPicture = { name: file.name || "Pasted picture", url: null, bytes: null, state: "sending", pct: 0, why: "", ref: null, at: 0 };
    this.list.push(picture);
    void (async () => {
      try {
        const small = await shrinkPicture(file);
        picture.bytes = new Uint8Array(await small.arrayBuffer());
        if (!this.has(picture)) return;
        picture.url = URL.createObjectURL(small);
      } catch {
        return this.fail(picture, "This picture could not be read. Save it as a PNG or JPEG and add it again.");
      }
      this.onchange?.();
      this.send(picture);
    })();
  }

  private has = (picture: RefPicture): boolean => this.list.includes(picture);

  private fail(picture: RefPicture, why: string): void {
    if (!this.has(picture)) return;
    Object.assign(picture, { state: "failed", why });
    this.onchange?.();
  }

  /** One upload at a time: they share one narrow bridge. */
  private send(picture: RefPicture): void {
    Object.assign(picture, { state: "sending", pct: 0, why: "", ref: null });
    this.onchange?.();
    this.queue = this.queue.then(async () => {
      if (!this.has(picture) || !picture.bytes) return;
      try {
        const answer = await sendParts(picture.bytes, (part) => (this.has(picture) ? uploadSocialRefPart(this.context, part) : Promise.reject(new Error("removed"))), (done, total) => {
          picture.pct = Math.round((100 * done) / total);
          this.onchange?.();
        });
        if (!answer?.ref) throw new Error("the server gave it no name");
        Object.assign(picture, { state: "ready", ref: answer.ref, at: Date.now() });
        this.onchange?.();
      } catch (error) {
        this.fail(picture, `This picture did not upload (${describeError(error)}).`);
      }
    });
  }

  /** Send a failed one again; one that could not be read has nothing to send. */
  retry(picture: RefPicture): void {
    if (picture.state === "failed" && picture.bytes) this.send(picture);
  }

  /** The server may have dropped or used these by now: send them again. *all*: whatever their age. True when any goes. */
  renew(all = false): boolean {
    const old = this.list.filter((p) => p.state === "ready" && (all || Date.now() - p.at > STALE_MS));
    for (const p of old) this.send(p);
    return old.length > 0;
  }

  remove(picture: RefPicture): void {
    this.list = this.list.filter((p) => p !== picture);
    if (picture.url) URL.revokeObjectURL(picture.url);
    this.onchange?.();
  }

  clear(): void {
    for (const p of [...this.list]) this.remove(p);
  }
}
