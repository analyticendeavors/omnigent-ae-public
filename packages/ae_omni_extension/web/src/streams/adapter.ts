// The streams site's Adapter (2026-12-11, Social tab PR 5): the schedule (livestreams/view.ts) on its own
// page at https://<streams host>/ae-streams/, for the co-host, reading the page's own API with its own cookie.
//
// Why a second adapter: the Admin Center reaches the server through the extension bridge, which this page
// does not have. Every call here is a same-origin fetch that carries the session cookie and the
// X-AE-Streams header the server asks of every write; a 401 (no cookie, an expired one, or a person taken
// off the member list) sends the browser to sign in again. Links open in a new tab with no opener and no
// referrer.

import type { Adapter, Field, FieldValue, LivestreamList, LivestreamsAnswer, SlotDetail } from "../livestreams/model";
import { copyText } from "../lot";

export const API = "/ae-streams/api";
export const LOGIN = "/ae-streams/auth/login";
export const LOGOUT = "/ae-streams/auth/logout";

/** A refusal from the streams API, in the server's own words. */
export class StreamsError extends Error {
  constructor(
    readonly status: number,
    message: string,
  ) {
    super(message);
  }
}

/** The schedule answer: the Admin Center's, minus the site link, plus who is signed in. */
export type StreamsAnswer = LivestreamsAnswer & { viewer?: string };

export interface StreamsDeps {
  fetch: typeof fetch;
  /** Send the browser to *url* (sign in again). */
  go(url: string): void;
  /** Called with the signed-in login each time the schedule is read. */
  onViewer?(login: string): void;
  copy?(text: string, html?: string): Promise<boolean>;
  open?(url: string): void;
}

function openTab(url: string): void {
  window.open(url, "_blank", "noopener,noreferrer");
}

export function streamsAdapter(deps: StreamsDeps): Adapter {
  const call = async <T>(path: string, init: RequestInit = {}): Promise<T> => {
    const headers = new Headers(init.headers);
    headers.set("X-AE-Streams", "1");
    headers.set("Accept", "application/json");
    const answer = await deps.fetch(`${API}${path}`, { ...init, headers, credentials: "same-origin", cache: "no-store", redirect: "error" });
    if (answer.status === 401) {
      deps.go(LOGIN);
      throw new StreamsError(401, "Signed out; signing in again");
    }
    let body: unknown = null;
    try {
      body = await answer.json();
    } catch {
      body = null;
    }
    if (!answer.ok) {
      const message = (body as { error?: { message?: unknown } } | null)?.error?.message;
      throw new StreamsError(answer.status, typeof message === "string" ? message : `Request failed (${answer.status})`);
    }
    return body as T;
  };
  return {
    list: async () => {
      const answer = await call<StreamsAnswer>("/schedule");
      if (typeof answer.viewer === "string") deps.onViewer?.(answer.viewer);
      // The page has no link to copy: the copy button stays hidden.
      return "off" in answer ? answer : ({ ...(answer as LivestreamList), site_url: null } as LivestreamList);
    },
    slot: (key) => call<SlotDetail>(`/slot/${encodeURIComponent(key)}`),
    set: (key: string, field: Field, value: FieldValue) =>
      call<SlotDetail>("/slot", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ key, field, value }),
      }),
    copy: deps.copy ?? copyText,
    open: (url) => {
      (deps.open ?? openTab)(url);
      return Promise.resolve();
    },
    describe: (error) => (error instanceof Error ? error.message : "Request failed"),
  };
}
