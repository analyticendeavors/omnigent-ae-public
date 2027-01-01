// The Videos place's Admin Center adapter (2026-12-31): `/v1/ae/videos` through the extension bridge. Pictures come
// in base64 parts, read as the Shorts review reads its files. Each row holds one address per kind: a newer picture, one
// that did not draw and the end of the page free it.

import type { ExtensionContext } from "@omnigent/extension-sdk";
import { AeRequestError, describeError } from "../api";
import { withTimeout } from "../requestTimeout";
import { fetchFileParts } from "../shortsReview/admin";
import type { VideosAdapter } from "./adapter";
import { conflictRow, listOf, type PictureKind, type VideoRow } from "./model";

const BASE = "/v1/ae/videos";

export function adminVideosAdapter(context: ExtensionContext): VideosAdapter {
  /** Picture addresses already made, by slug and kind. */
  const held = new Map<string, { sha: string | undefined; src: Promise<string> }>();
  const free = (key: string): void => {
    const old = held.get(key);
    held.delete(key);
    old?.src.then((src) => URL.revokeObjectURL(src), () => undefined);
  };
  const keyOf = (row: VideoRow, kind: PictureKind): string => `${row.slug}/${kind}`;
  const call = async <T>(method: "GET" | "POST", path: string, body?: unknown): Promise<T> => {
    const response = await withTimeout(context.server.request({ method, path, body }));
    if (!response.ok) throw new AeRequestError(response.status, response.body);
    return response.body as T;
  };
  const at = (slug: string): string => `${BASE}/${encodeURIComponent(slug)}`;
  const status = (error: unknown): number | null => (error instanceof AeRequestError ? error.status : null);
  return {
    other: "Steve",
    list: async () => {
      try {
        return listOf(await call("GET", BASE));
      } catch (error) {
        if (status(error) === 404) return null;
        throw error;
      }
    },
    read: async (slug) => (await call<{ video: VideoRow }>("GET", at(slug))).video,
    answer: async (slug, body) => (await call<{ video: VideoRow }>("POST", `${at(slug)}/answer`, body)).video,
    picture: (row, kind, progress) => {
      const key = keyOf(row, kind);
      const sha = row.pictures[kind]?.sha256;
      const old = held.get(key);
      if (old && old.sha === sha) return old.src;
      free(key);
      const made = { sha, src: fetchFileParts((path) => call("GET", path), `${at(row.slug)}/picture/${kind}`, progress, sha) };
      held.set(key, made);
      made.src.catch(() => held.get(key) === made && held.delete(key));
      return made.src;
    },
    drop: (row, kind) => {
      const key = keyOf(row, kind);
      if (held.get(key)?.sha === row.pictures[kind]?.sha256) free(key); // a newer one stays
    },
    close: () => [...held.keys()].forEach(free),
    describe: describeError,
    conflict: (error) => (error instanceof AeRequestError && error.status === 409 ? conflictRow(error.body) : null),
    status,
  };
}
