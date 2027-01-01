// The video checks' server calls (2026-12-31): `/v1/ae/videos/checks` through the extension bridge, each with a time
// limit. An interface, so the tests and the page read the same way. Only the Admin Center has these.

import type { ExtensionContext } from "@omnigent/extension-sdk";
import { AeRequestError, describeError } from "../api";
import { withTimeout } from "../requestTimeout";
import { fetchFileParts } from "../shortsReview/admin";
import type { Filter } from "../social/model";
import type { DraftContent, Part } from "./drafts";
import { type CheckDetail, type ChecksList, checksOf, detailOf, type Job, type OlderPage, type Tick } from "./checks";

const BASE = "/v1/ae/videos/checks";

export interface DraftSend {
  rev: number;
  answer: "publish" | "skip";
  sha256: string;
  content?: DraftContent;
}
export interface ChecksAdapter {
  /** Null while there are no checks: the card is off, nothing was read yet, or a server from before them. */
  list(): Promise<ChecksList | null>;
  older(page: number, filter: Filter): Promise<OlderPage>;
  jobs(): Promise<Job[]>;
  /** Null when the video is not in the checks any more. */
  read(video: string): Promise<CheckDetail | null>;
  /** The video as the server holds it after; null when the answer did not carry it. */
  tick(video: string, tick: Tick, on: boolean): Promise<CheckDetail | null>;
  blog(video: string): Promise<CheckDetail | null>;
  /** His answer to the draft he read. */
  draft(video: string, part: Part, answer: DraftSend): Promise<CheckDetail | null>;
  /** Takes back a skip. */
  undoDraft(video: string, part: Part, rev: number): Promise<CheckDetail | null>;
  thumb(video: string, sha: string): Promise<string>;
  /** The page goes away: free every picture. */
  close?(): void;
  describe(error: unknown): string;
  /** The video as a 409 carries it, under `state`; null for any other error. */
  conflict(error: unknown): CheckDetail | null;
  status(error: unknown): number | null;
}

/** The calls under *base*, each with a time limit; what the two adapters here share. */
export function videosCalls(context: ExtensionContext, base: string) {
  const call = async (method: "GET" | "POST", path: string, body?: unknown): Promise<unknown> => {
    const response = await withTimeout(context.server.request({ method, path: `${base}${path}`, body }));
    if (!response.ok) throw new AeRequestError(response.status, response.body);
    return response.body;
  };
  const status = (error: unknown): number | null => (error instanceof AeRequestError ? error.status : null);
  const orNull = async <T>(read: () => Promise<T>): Promise<T | null> => {
    try {
      return await read();
    } catch (error) {
      if (status(error) === 404) return null;
      throw error;
    }
  };
  return { call, status, orNull };
}

export function adminChecksAdapter(context: ExtensionContext): ChecksAdapter {
  const held = new Map<string, Promise<string>>();
  const { call, status, orNull } = videosCalls(context, BASE);
  const at = (video: string): string => `/${encodeURIComponent(video)}`;
  return {
    list: () => orNull(async () => checksOf(await call("GET", ""))),
    older: async (page, filter) => {
      const body = (await call("GET", `/older?page=${page}${filter === "all" ? "" : `&channel=${filter}`}`)) as OlderPage | null;
      return { ...body, videos: Array.isArray(body?.videos) ? body.videos : [] };
    },
    jobs: async () => {
      const body = (await call("GET", "/jobs")) as { jobs?: Job[] } | null;
      return Array.isArray(body?.jobs) ? body.jobs : [];
    },
    read: (video) => orNull(async () => detailOf(await call("GET", at(video)))),
    tick: async (video, tick, on) => detailOf(await call("POST", `${at(video)}/tick`, { tick, on })),
    blog: async (video) => detailOf(await call("POST", `${at(video)}/blog`, {})),
    draft: async (video, part, answer) => detailOf(await call("POST", `${at(video)}/drafts/${part}`, answer)),
    undoDraft: async (video, part, rev) => detailOf(await call("POST", `${at(video)}/drafts/${part}/undo`, { rev })),
    thumb: (video, sha) => {
      const key = `${video}/${sha}`;
      const old = held.get(key);
      if (old) return old;
      const made = fetchFileParts((path) => call("GET", path), `${at(video)}/thumb`, undefined, sha);
      held.set(key, made);
      made.catch(() => held.delete(key));
      return made;
    },
    close: () => {
      for (const src of held.values()) src.then((url) => URL.revokeObjectURL(url), () => undefined);
      held.clear();
    },
    describe: describeError,
    conflict: (error) => (error instanceof AeRequestError && error.status === 409 ? detailOf((error.body as { state?: unknown } | null)?.state) : null),
    status,
  };
}
