// The Streams site's Shorts review adapter (2026-12-19): the review view (shortsReview/view.ts) on the co-host's
// page, reading `/ae-streams/api/shorts...` with the page's own cookie, AE-channel streams only (the server
// answers 404 for any other).
//
// Why a second adapter: this page has no extension bridge. Every call is a same-origin fetch with the session
// cookie and the X-AE-Streams header the server asks of every write; a 401 sends the browser to sign in again.
// Video plays straight from the Range route (`.../preview.mp4`), which the site's CSP admits with
// media-src 'self', so nothing is cached here.

import type { ReviewAdapter } from "../shortsReview/adapter";
import { type ListAnswer, type ReadAnswer, staleState } from "../shortsReview/model";
import { API, LOGIN, StreamsError, type StreamsDeps } from "./adapter";

/** A refusal that also carries the body, so a 409's current stream is not lost. */
export class ShortsSiteError extends StreamsError {
  constructor(
    status: number,
    message: string,
    readonly body: unknown,
  ) {
    super(status, message);
  }
}

async function copyPlain(text: string): Promise<boolean> {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch {
    return false;
  }
}

/**
 * The page's own address for one stream's review: what Copy link for Steve copies. A hash route, because the
 * server serves the page's shell at /ae-streams/ only.
 */
export const siteShortsPath = (video: string): string => `/ae-streams/#shorts/${encodeURIComponent(video)}`;

/** The page's own API: *call* reads, *post* writes; a 401 sends the browser to sign in again. */
export function siteCall(deps: Pick<StreamsDeps, "fetch" | "go">): { call: <T>(path: string, init?: RequestInit) => Promise<T>; post: <T>(path: string, body: unknown) => Promise<T> } {
  const call = async <T>(path: string, init: RequestInit = {}): Promise<T> => {
    const headers = new Headers(init.headers);
    headers.set("X-AE-Streams", "1");
    headers.set("Accept", "application/json");
    const answer = await deps.fetch(`${API}${path}`, { ...init, headers, credentials: "same-origin", cache: "no-store", redirect: "error" });
    if (answer.status === 401) {
      deps.go(LOGIN);
      throw new ShortsSiteError(401, "Signed out; signing in again", null);
    }
    let body: unknown = null;
    try {
      body = await answer.json();
    } catch {
      body = null;
    }
    if (!answer.ok) {
      const message = (body as { error?: { message?: unknown } } | null)?.error?.message;
      throw new ShortsSiteError(answer.status, typeof message === "string" ? message : `Request failed (${answer.status})`, body);
    }
    return body as T;
  };
  const post = <T>(path: string, body: unknown): Promise<T> =>
    call<T>(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  return { call, post };
}

export function streamsReviewAdapter(deps: Omit<StreamsDeps, "onViewer">, origin: string = typeof location !== "undefined" ? location.origin : ""): ReviewAdapter {
  const { call, post } = siteCall(deps);
  const v = encodeURIComponent;
  return {
    surface: "streams",
    list: async () => {
      try {
        return await call<ListAnswer>("/shorts");
      } catch (error) {
        // The site answers 404 while the review is turned off on the server.
        if (error instanceof StreamsError && error.status === 404) return { off: true };
        throw error;
      }
    },
    read: async (video) => {
      try {
        return await call<ReadAnswer>(`/shorts/${v(video)}`);
      } catch (error) {
        // Off, the site's own bare "Not found." 404; an unknown stream says so in words and stays an error.
        if (error instanceof StreamsError && error.status === 404 && error.message === "Not found.") return { off: true };
        throw error;
      }
    },
    decide: (video, rev, set) => post(`/shorts/${v(video)}/decide`, { rev, set }),
    publish: (video, rev, date, retry) => post(`/shorts/${v(video)}/publish`, { rev, date, retry }),
    fix: (video, rev, fix) => post(`/shorts/${v(video)}/fix`, { rev, fix }),
    media: (video, cid, kind) => Promise.resolve(`${API}/shorts/${v(video)}/${v(cid)}/${kind === "preview" ? "preview.mp4" : "stills.png"}`),
    copy: deps.copy ?? copyPlain,
    open: (url) => (deps.open ?? ((target: string) => window.open(target, "_blank", "noopener,noreferrer")))(url),
    streamsLink: (video) => `${origin}${siteShortsPath(video)}`,
    describe: (error) => (error instanceof Error ? error.message : "Request failed"),
    status: (error) => (error instanceof StreamsError ? error.status : null),
    staleState: (error) => (error instanceof ShortsSiteError && error.status === 409 ? staleState(error.body) : null),
  };
}
