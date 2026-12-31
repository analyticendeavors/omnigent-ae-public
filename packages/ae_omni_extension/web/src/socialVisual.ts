// The picture a Social post shares (2026-11-07). The page's frame can show only `data:` and
// `blob:` images and cannot fetch, so the server fetches the picture and hands it over in base64
// pieces (GET /social/visual/{slot}/{part}, each under the bridge's 32,768-character cap). This
// module joins them into one Blob, keeps it for the page's life, and builds the File the share
// sheet takes. The editor loads it when it opens, so the File exists before the tap: a fetch
// after the tap would outlast the tap's permission to open the share sheet.

import type { ExtensionContext } from "@omnigent/extension-sdk";
import { AeRequestError, fetchSocialVisual, type SocialMadeVisual, type SocialSlot, type SocialThumb } from "./api";

/** Pieces asked for at once; a 3 MB picture is about 175 of them. */
const PARALLEL = 4;

const loaded = new Map<string, Blob>();
const loading = new Map<string, Promise<Blob | null>>();
const failed = new Set<string>();
/** Failed because the server has no such picture (404); known until a load brings one. */
const missing = new Set<string>();

/**
 * What a cached picture belongs to: the slot and the picture's identity (the video id, or the
 * tool's image link). A tool whose image link changed is a new key, so the old picture is never
 * shared for it (2026-11-07 review).
 */
const keyOf = (slot: SocialSlot): string => `${slot.id}|${slot.visual?.key ?? ""}`;

/** Forget every picture (tests start clean). */
export function resetVisuals(): void {
  loaded.clear();
  loading.clear();
  failed.clear();
  missing.clear();
  previews.clear();
  sizing.clear();
  motions.clear();
  motionLoading.clear();
  motionWanted.clear();
}

/** The picture if it has loaded; never waits. */
export const loadedVisual = (slot: SocialSlot): Blob | null => loaded.get(keyOf(slot)) ?? null;

/** Where the picture stands: "none" (the post has none), "loading", "ready" or "failed". */
export function visualState(slot: SocialSlot): "none" | "loading" | "ready" | "failed" {
  if (!slot.visual) return "none";
  const key = keyOf(slot);
  if (loaded.has(key)) return "ready";
  return failed.has(key) ? "failed" : "loading";
}

function decode(b64: string): Uint8Array {
  const binary = atob(b64);
  const bytes = new Uint8Array(binary.length);
  for (let i = 0; i < binary.length; i += 1) bytes[i] = binary.charCodeAt(i);
  return bytes;
}

/** The made picture a visual key names ("c2:sha"), so a fetch never races a new choice. */
const madeCandidate = (slot: SocialSlot): string | undefined =>
  slot.visual?.kind === "made" ? slot.visual.key?.split(":")[0] : undefined;

async function download(
  context: ExtensionContext,
  slotId: string,
  pick: Parameters<typeof fetchSocialVisual>[3] = {},
  progress?: (done: number, parts: number) => void,
  begun?: (first: Uint8Array) => void,
  video?: string,
): Promise<Blob> {
  const ask = async (part: number) => {
    const got = await fetchSocialVisual(context, slotId, part, pick);
    // The server can move a thumbnail to another video: never mix two, or keep one under the wrong key.
    if (video && got.video_id !== undefined && got.video_id !== video) throw new Error("the video changed; reload the post");
    return got;
  };
  const first = await ask(0);
  let done = 1;
  progress?.(done, first.parts);
  const pieces: Uint8Array[] = new Array<Uint8Array>(first.parts);
  pieces[0] = decode(first.data);
  begun?.(pieces[0]);
  const rest = Array.from({ length: first.parts - 1 }, (_, i) => i + 1);
  const worker = async (): Promise<void> => {
    for (let part = rest.shift(); part !== undefined; part = rest.shift()) {
      pieces[part] = decode((await ask(part)).data);
      done += 1;
      progress?.(done, first.parts);
    }
  };
  await Promise.all(Array.from({ length: Math.min(PARALLEL, rest.length) }, worker));
  return new Blob(pieces as BlobPart[], { type: first.type });
}

export interface PixelSize {
  width: number;
  height: number;
}

/** The size a JPEG or a PNG gives at its start; null when it is not in *bytes*. */
export function sizeIn(bytes: Uint8Array): PixelSize | null {
  const at = (i: number, n: number): number => bytes.subarray(i, i + n).reduce((all, b) => all * 256 + b, 0);
  let height = 0;
  let width = 0;
  if (bytes.length >= 24 && at(0, 4) === 0x89504e47) [width, height] = [at(16, 4), at(20, 4)];
  else if (at(0, 2) === 0xffd8)
    for (let i = 2; i + 9 <= bytes.length && bytes[i] === 0xff; i += 2 + at(i + 2, 2)) {
      const kind = bytes[i + 1];
      // A frame header (SOF); C4, C8 and CC in the same range are tables.
      if (kind < 0xc0 || kind > 0xcf || kind === 0xc4 || kind === 0xc8 || kind === 0xcc) continue;
      [height, width] = [at(i + 5, 2), at(i + 7, 2)];
      break;
    }
  return width && height ? { width, height } : null;
}

/** The size of each full picture asked for, known from its first piece. */
const sizing = new Map<string, Promise<PixelSize | null>>();
/** How large *slot*'s picture will be, before all of it is here; null when that is not known. */
export const visualSize = (slot: SocialSlot): Promise<PixelSize | null> => sizing.get(keyOf(slot)) ?? Promise.resolve(null);

function downloadFull(context: ExtensionContext, slot: SocialSlot): Promise<Blob> {
  let tell: (size: PixelSize | null) => void = () => undefined;
  sizing.set(keyOf(slot), new Promise((resolve) => (tell = resolve)));
  const task = download(context, slot.id, { c: madeCandidate(slot) }, undefined, (first) => tell(sizeIn(first)));
  task.catch(() => tell(null));
  return task;
}

/**
 * Start loading *slot*'s picture (once); resolves to it, or null when the post has none or the
 * server could not fetch it. A failure is not remembered, so opening the post again retries.
 */
export function loadVisual(context: ExtensionContext, slot: SocialSlot): Promise<Blob | null> {
  return slot.visual ? loadOnce(keyOf(slot), () => downloadFull(context, slot)) : Promise.resolve(null);
}

function loadOnce(key: string, begin: () => Promise<Blob>): Promise<Blob | null> {
  const have = loaded.get(key);
  if (have) return Promise.resolve(have);
  const pending = loading.get(key);
  if (pending) return pending;
  failed.delete(key);
  const task = begin().then(
    (blob) => {
      loaded.set(key, blob);
      missing.delete(key);
      loading.delete(key);
      return blob;
    },
    (error: unknown) => {
      loading.delete(key);
      failed.add(key);
      if (error instanceof AeRequestError && error.status === 404) missing.add(key);
      else missing.delete(key);
      return null;
    },
  );
  loading.set(key, task);
  return task;
}

/** *slot*'s picture for one look: the one kept here, or on its way, else a download that is not kept. */
export function lookAtVisual(context: ExtensionContext, slot: SocialSlot): Promise<Blob | null> {
  const key = keyOf(slot);
  if (loaded.has(key) || loading.has(key)) return loadVisual(context, slot);
  return downloadFull(context, slot).catch(() => null);
}

/** *blob* came for *slot*'s picture and cannot be shown: it failed, and the next load asks for it again. */
export const spoilVisual = (slot: SocialSlot, blob: Blob): void => spoil(keyOf(slot), blob);

function spoil(key: string, blob: Blob): void {
  if (loaded.get(key) !== blob) return;
  loaded.delete(key);
  failed.add(key);
}

// ── Thumbnails to download (2026-12-29): the Short's and the video's, beside the picture the post shares ──

/** The wide one has the key a post's own thumbnail has, so the two are one download. */
const thumbKey = (slot: SocialSlot, thumb: SocialThumb): string => `${slot.id}|${thumb.id === "short" ? "short:" : ""}${thumb.key}`;

/** *thumb* and the picture *slot* shares are one file here: they load, fail and retry together. */
export const isOwnVisual = (slot: SocialSlot, thumb: SocialThumb): boolean => thumbKey(slot, thumb) === keyOf(slot);

/** Load *thumb* (once), as `loadVisual` does. */
export const loadThumb = (context: ExtensionContext, slot: SocialSlot, thumb: SocialThumb): Promise<Blob | null> =>
  loadOnce(thumbKey(slot, thumb), () => download(context, slot.id, { thumb: thumb.id }, undefined, undefined, thumb.key));

export const loadedThumb = (slot: SocialSlot, thumb: SocialThumb): Blob | null => loaded.get(thumbKey(slot, thumb)) ?? null;

/** "missing": the video was made private or replaced. It stays missing while it is asked for again, so its row never comes and goes. */
export function thumbState(slot: SocialSlot, thumb: SocialThumb): "loading" | "ready" | "failed" | "missing" {
  const key = thumbKey(slot, thumb);
  if (loaded.has(key)) return "ready";
  if (missing.has(key)) return "missing";
  return failed.has(key) ? "failed" : "loading";
}

/** As `spoilVisual`. */
export const spoilThumb = (slot: SocialSlot, thumb: SocialThumb, blob: Blob): void => spoil(thumbKey(slot, thumb), blob);

const previews = new Map<string, Promise<Blob | null>>();

/**
 * The small tile of one made picture (2026-11-15), loaded once per picture; null when it
 * could not load (a later call tries again).
 */
export function loadPreview(context: ExtensionContext, slotId: string, made: SocialMadeVisual): Promise<Blob | null> {
  const key = `${slotId}|${made.key}`;
  const have = previews.get(key);
  if (have) return have;
  const task = download(context, slotId, { c: made.id, preview: true }).catch(() => {
    previews.delete(key);
    return null;
  });
  previews.set(key, task);
  return task;
}

/** The small tile of *made* cannot be shown: the next `loadPreview` asks for it again. */
export const forgetPreview = (slotId: string, made: SocialMadeVisual): void => void previews.delete(`${slotId}|${made.key}`);

// ── Motion (2026-12-01): a made picture's animated GIF, loaded only when asked ──

const motions = new Map<string, Blob>();
/** GIF downloads under way, one per picture, with every caller waiting to hear its progress. */
const motionLoading = new Map<string, { task: Promise<Blob>; listeners: Set<(done: number, parts: number) => void> }>();
/** The pictures the picker has switched to Motion, by `keyOf`. */
const motionWanted = new Set<string>();

/** The made candidate the slot shares, when it has an animated GIF. */
export function motionCandidate(slot: SocialSlot): SocialMadeVisual | null {
  const id = madeCandidate(slot);
  return slot.visuals?.find((m) => m.id === id && m.motion === true) ?? null;
}

/** Whether the picker's switch is on Motion for the picture the slot shares. */
export const motionOn = (slot: SocialSlot): boolean => motionCandidate(slot) !== null && motionWanted.has(keyOf(slot));

export function setMotion(slot: SocialSlot, on: boolean): void {
  if (on) motionWanted.add(keyOf(slot));
  else motionWanted.delete(keyOf(slot));
}

/** What leaves the page: the untouched GIF while Motion is on (null until it loads), else the still. */
export const sharedVisual = (slot: SocialSlot): Blob | null =>
  motionOn(slot) ? (motions.get(keyOf(slot)) ?? null) : loadedVisual(slot);

/**
 * The shared candidate's GIF. One download per picture, shared by every caller; rejects when it
 * cannot load (a later call tries again). It is kept while the picture is on Motion.
 */
export function loadMotion(
  context: ExtensionContext,
  slot: SocialSlot,
  progress?: (done: number, parts: number) => void,
): Promise<Blob> {
  const made = motionCandidate(slot);
  if (!made) return Promise.reject(new Error("this picture has no motion"));
  const key = keyOf(slot);
  const have = motions.get(key);
  if (have) return Promise.resolve(have);
  let pending = motionLoading.get(key);
  if (!pending) {
    const listeners = new Set<(done: number, parts: number) => void>();
    const pick = { c: made.id, sha: made.key, motion: true };
    const task = download(context, slot.id, pick, (done, parts) => {
      for (const hear of listeners) hear(done, parts);
    })
      .then((blob) => {
        if (motionWanted.has(key)) motions.set(key, blob);
        return blob;
      })
      .finally(() => motionLoading.delete(key));
    pending = { task, listeners };
    motionLoading.set(key, pending);
  }
  if (progress) pending.listeners.add(progress);
  return pending.task;
}

/** *made*'s GIF for one look at full size: the one already here, else a download that is not kept. */
export function loadGif(context: ExtensionContext, slotId: string, made: SocialMadeVisual, progress?: (done: number, parts: number) => void): Promise<Blob> {
  const key = `${slotId}|${made.id}:${made.key}`;
  const have = motions.get(key);
  return have ? Promise.resolve(have) : download(context, slotId, { c: made.id, sha: made.key, motion: true }, progress);
}

/**
 * Revoke the display URL of the GIF the picker shows for *slotId*, and let go of the post's
 * GIFs that are no longer on Motion (each can be several MB).
 */
export function revokeMotionUrl(slotId: string): void {
  const url = shown.get(`motion|${slotId}`);
  if (url) URL.revokeObjectURL(url);
  shown.delete(`motion|${slotId}`);
  for (const key of motions.keys()) if (key.startsWith(`${slotId}|`) && !motionWanted.has(key)) motions.delete(key);
}

/** The picker closed: its post is back on Still and its GIF's display URL is revoked. */
export function dropMotion(slotId: string): void {
  for (const key of motionWanted) if (key.startsWith(`${slotId}|`)) motionWanted.delete(key);
  revokeMotionUrl(slotId);
}

const EXTENSIONS: Record<string, string> = { "image/png": "png", "image/gif": "gif" };

/** The File the share sheet takes, named for the post ("my-title.jpg"). */
export function visualFile(blob: Blob, name: string): File {
  const slug =
    name
      .toLowerCase()
      .replace(/[^a-z0-9]+/g, "-")
      .replace(/^-+|-+$/g, "")
      .slice(0, 60) || "post";
  return new File([blob], `${slug}.${EXTENSIONS[blob.type] ?? "jpg"}`, { type: blob.type });
}

const urls = new WeakMap<Blob, string>();

/** A `blob:` URL for the picture (one per picture), or null where the page cannot make one. */
export function visualUrl(blob: Blob): string | null {
  const have = urls.get(blob);
  if (have) return have;
  try {
    if (typeof URL.createObjectURL !== "function") return null;
    const url = URL.createObjectURL(blob);
    urls.set(blob, url);
    return url;
  } catch {
    return null;
  }
}

/** Whether this browser can put an image on the clipboard (the Clipboard API's image write). */
export function canCopyPicture(): boolean {
  return typeof ClipboardItem !== "undefined" && typeof navigator !== "undefined" && typeof navigator.clipboard?.write === "function";
}

/** How long the canvas gets to make the PNG before the copy gives up. */
export const PNG_TIMEOUT_MS = 10_000;
const PNG_FAILED = "Could not prepare the picture for copying; use Download.";

/** Draw a picture that is not a PNG onto a canvas and read it back as a PNG (the clipboard takes only PNG in most browsers). */
async function asPng(blob: Blob): Promise<Blob> {
  if (blob.type === "image/png") return blob;
  const bitmap = await createImageBitmap(blob);
  try {
    const canvas = document.createElement("canvas");
    canvas.width = bitmap.width;
    canvas.height = bitmap.height;
    const context = canvas.getContext("2d");
    if (!context) throw new Error(PNG_FAILED);
    context.drawImage(bitmap, 0, 0);
    return await new Promise<Blob>((resolve, reject) => {
      const timer = setTimeout(() => reject(new Error(PNG_FAILED)), PNG_TIMEOUT_MS);
      canvas.toBlob((out) => {
        clearTimeout(timer);
        if (out) resolve(out);
        else reject(new Error(PNG_FAILED));
      }, "image/png");
    });
  } finally {
    // The decoded bitmap holds memory until it is closed, on success and on failure alike.
    bitmap.close();
  }
}

/**
 * Put the picture on the clipboard as image/png (the only image type the clipboard takes). Call it from
 * the click handler: `clipboard.write` starts at once, inside the tap, with the PNG still being made
 * (a ClipboardItem takes a promise), so a JPEG or WebP conversion never pushes the write past the
 * user gesture. Returns null when it went, else the reason in plain words.
 */
export async function copyPicture(blob: Blob): Promise<string | null> {
  if (!canCopyPicture()) return "this browser cannot copy pictures";
  try {
    await navigator.clipboard.write([new ClipboardItem({ "image/png": asPng(blob) })]);
    return null;
  } catch (error) {
    const reason = (error as { message?: unknown } | null)?.message;
    return typeof reason === "string" && reason ? reason : "the browser refused";
  }
}

/** How long Download's own URL lives after the click (the browser starts the save at the click). */
export const DOWNLOAD_URL_MS = 1_000;

/** Save the picture as a file named for the post (the name the share sheet uses). True when the click was made. */
export function downloadPicture(blob: Blob, name: string): boolean {
  // Its own short-lived URL, revoked soon after the click, so it never outlives the save.
  let url: string;
  try {
    if (typeof URL.createObjectURL !== "function") return false;
    url = URL.createObjectURL(blob);
  } catch {
    return false;
  }
  const file = visualFile(blob, name);
  const link = document.createElement("a");
  link.href = url;
  link.download = file.name;
  link.rel = "noopener";
  link.hidden = true;
  document.body.appendChild(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(url), DOWNLOAD_URL_MS);
  return true;
}

// The display URLs an opened Social row makes: one per slot, revoked when the row's picture is replaced and
// when the Admin Center page is left (an object URL holds its picture in memory until it is revoked).
const shown = new Map<string, string>();

/** A fresh `blob:` URL for *slotId*'s opened row, revoking the one that row showed before. Null where the page cannot make one. */
export function showPictureUrl(slotId: string, blob: Blob): string | null {
  try {
    if (typeof URL.createObjectURL !== "function") return null;
    const url = URL.createObjectURL(blob);
    const old = shown.get(slotId);
    if (old) URL.revokeObjectURL(old);
    shown.set(slotId, url);
    return url;
  } catch {
    return null;
  }
}

/** Revoke every display URL (the Admin Center page was left; the tests start clean). */
export function revokePictureUrls(): void {
  for (const url of shown.values()) URL.revokeObjectURL(url);
  shown.clear();
  motionWanted.clear();
  motions.clear();
}

/** A picture's pixel size, measured once per Blob (null where the page cannot decode it). */
const sizes = new WeakMap<Blob, Promise<{ width: number; height: number } | null>>();
export function measure(blob: Blob): Promise<{ width: number; height: number } | null> {
  const have = sizes.get(blob);
  if (have) return have;
  const task = new Promise<{ width: number; height: number } | null>((resolve) => {
    const url = visualUrl(blob);
    if (!url || typeof Image === "undefined") {
      resolve(null);
      return;
    }
    const image = new Image();
    image.onload = () => resolve({ width: image.naturalWidth, height: image.naturalHeight });
    image.onerror = () => resolve(null);
    image.src = url;
  });
  sizes.set(blob, task);
  return task;
}
