// The Shorts review's Admin Center adapter (2026-12-19): `/v1/ae/shorts-review` through the extension bridge.
//
// Off: the server answers {"off": true, "card": "shorts_review"} until AE_PRIVATE_CARDS lists the card, and 404
// before the routes deploy; both read as off. Video: the preview mp4 comes in base64 parts of at most 24,000
// characters (the bridge cap, like socialVisual.ts does for pictures), only when the owner presses play, and is
// kept as a blob URL per Short and sha256 for the rest of the visit. One stream is read the same way, in base64
// parts (a full ten-clip stream measured 45,499 characters, over the bridge's 32,768), checked by rev and sha256.
// A save refused with the stream's state attached can be too large for the bridge too; it reads as a stale 409.

import type { ExtensionContext } from "@omnigent/extension-sdk";
import { AeRequestError, describeError } from "../api";
import { copyText } from "../lot";
import { FileMoved, type ReviewAdapter } from "./adapter";
import { type ListAnswer, type ReadAnswer, staleState } from "./model";

const BASE = "/v1/ae/shorts-review";

/** Blob URLs already made, by video, cid, kind and sha256: a Short loads once per visit. */
const cache = new Map<string, Promise<string>>();

interface Part {
  part: number;
  parts: number;
  sha256: string;
  type: string;
  data: string;
}

function decode(data: string): Uint8Array {
  const raw = atob(data);
  const bytes = new Uint8Array(raw.length);
  for (let i = 0; i < raw.length; i++) bytes[i] = raw.charCodeAt(i);
  return bytes;
}

interface ReadPart {
  part: number;
  parts: number;
  rev: number;
  sha256: string;
  data: string;
}

/** Thrown when the stream changed between two parts of one read. */
class Moved extends Error {}

/** One file in base64 parts under *path*, as an address the page may show or play; with *sha*, only that very file. */
export async function fetchFileParts(read: (path: string) => Promise<unknown>, path: string, progress?: (done: number, total: number) => void, sha?: string): Promise<string> {
  const first = (await read(`${path}/0`)) as Part;
  if (sha && first.sha256 !== sha) throw new FileMoved();
  const chunks: Uint8Array[] = [decode(first.data)];
  progress?.(1, first.parts);
  for (let part = 1; part < first.parts; part++) {
    const next = (await read(`${path}/${part}`)) as Part;
    if (next.sha256 !== first.sha256) throw new FileMoved();
    chunks.push(decode(next.data));
    progress?.(part + 1, first.parts);
  }
  return URL.createObjectURL(new Blob(chunks as BlobPart[], { type: first.type }));
}

export function adminReviewAdapter(context: ExtensionContext, streamsSite: () => string | null = () => null): ReviewAdapter {
  const call = async <T>(method: "GET" | "POST", path: string, body?: unknown): Promise<T> => {
    let response: Awaited<ReturnType<typeof context.server.request>>;
    try {
      response = await context.server.request({ method, path, body });
    } catch (error) {
      // A save's own answer is small; only a refusal carrying the whole stream can be too large.
      if (method === "POST" && (error as { code?: unknown } | null)?.code === "ResponseTooLarge") throw new AeRequestError(409, { error: { code: "conflict", message: "changed elsewhere" } });
      throw error;
    }
    if (!response.ok) throw new AeRequestError(response.status, response.body);
    return response.body as T;
  };
  const offOr404 = async <T>(read: () => Promise<T>): Promise<T | { off: true }> => {
    try {
      const answer = await read();
      return answer && typeof answer === "object" && (answer as { off?: unknown }).off === true ? { off: true } : answer;
    } catch (error) {
      if (error instanceof AeRequestError && error.status === 404 && /not turned on/i.test(error.message)) return { off: true };
      throw error;
    }
  };
  const readOnce = async (video: string): Promise<ReadAnswer> => {
    const path = `${BASE}/${encodeURIComponent(video)}/part`;
    const first = await call<ReadPart | { off: true }>("GET", `${path}/0`);
    if ((first as { off?: unknown }).off === true) return { off: true };
    const head = first as ReadPart;
    let text = head.data;
    for (let part = 1; part < head.parts; part++) {
      const next = await call<ReadPart>("GET", `${path}/${part}`);
      if (next.rev !== head.rev || next.sha256 !== head.sha256 || next.parts !== head.parts) throw new Moved();
      text += next.data;
    }
    return JSON.parse(new TextDecoder().decode(decode(text))) as ReadAnswer;
  };
  const readParts = async (video: string): Promise<ReadAnswer> => {
    try {
      return await readOnce(video);
    } catch (error) {
      if (!(error instanceof Moved)) throw error;
      return readOnce(video).catch((again: unknown) => {
        throw again instanceof Moved ? new Error("The review kept changing while it loaded; reload to try again.") : again;
      });
    }
  };
  return {
    surface: "admin",
    list: () => offOr404(() => call<ListAnswer>("GET", BASE)) as Promise<ListAnswer>,
    read: (video) => offOr404(() => readParts(video)) as Promise<ReadAnswer>,
    decide: (video, rev, set) => call("POST", `${BASE}/${encodeURIComponent(video)}/decide`, { rev, set }),
    publish: (video, rev, date, retry) => call("POST", `${BASE}/${encodeURIComponent(video)}/publish`, { rev, date, retry }),
    fix: (video, rev, fix) => call("POST", `${BASE}/${encodeURIComponent(video)}/fix`, { rev, fix }),
    media: (video, cid, kind, sha, progress) => {
      const key = `${video}/${cid}/${kind}/${sha}`;
      let held = cache.get(key);
      if (!held) {
        held = fetchFileParts((path) => call("GET", path), `${BASE}/${encodeURIComponent(video)}/media/${encodeURIComponent(cid)}/${kind}`, progress);
        cache.set(key, held);
        held.catch(() => cache.delete(key));
      }
      return held;
    },
    copy: (text) => copyText(text),
    open: (url) => void Promise.resolve(context.navigation.openExternal(url)).catch(() => undefined),
    streamsLink: (video) => {
      const site = streamsSite();
      return site ? `${site.replace(/\/+$/, "")}/#shorts/${encodeURIComponent(video)}` : null;
    },
    describe: describeError,
    status: (error) => (error instanceof AeRequestError ? error.status : null),
    staleState: (error) => (error instanceof AeRequestError && error.status === 409 ? staleState(error.body) : null),
  };
}
