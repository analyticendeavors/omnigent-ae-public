// The Shorts review's two ways to the server (2026-12-19): the Admin Center through the extension bridge
// (admin.ts) and the Streams site with its own cookie (streams/shortsAdapter.ts). The view (view.ts) only
// knows this interface, the way livestreams/view.ts serves both surfaces through its Adapter.
//
// Video differs most: the Admin Center frame cannot load a URL from the server, so its preview comes as base64
// parts under the bridge cap and plays from a blob URL; the Streams site plays the direct Range route.

import type { Choice, FixSpec, ListAnswer, MediaKind, ReadAnswer, StreamView } from "./model";

/** The file on the server is another one than was asked for, or changed while it loaded. */
export class FileMoved extends Error {
  constructor() {
    super("The file changed while it loaded; try again.");
  }
}

export interface Saved {
  ok?: boolean;
  rev: number;
  job?: string;
}

export interface ReviewAdapter {
  surface: "admin" | "streams";
  list(): Promise<ListAnswer>;
  read(video: string): Promise<ReadAnswer>;
  decide(video: string, rev: number, set: Choice): Promise<Saved>;
  publish(video: string, rev: number, date: string | null, retry: string[]): Promise<Saved>;
  fix(video: string, rev: number, fix: FixSpec): Promise<Saved>;
  /** A URL the page's <video> or <img> can load; *progress* hears parts as they come (bridge only). */
  media(video: string, cid: string, kind: MediaKind, sha: string, progress?: (done: number, total: number) => void): Promise<string>;
  copy(text: string): Promise<boolean>;
  open(url: string): void;
  /** The Streams site's address for this stream (Copy link for Steve), or null when it is not known. */
  streamsLink(video: string): string | null;
  describe(error: unknown): string;
  /** The HTTP status of a refusal, or null for a dropped connection. */
  status(error: unknown): number | null;
  /** The current stream a 409 carried, if it did. */
  staleState(error: unknown): StreamView | null;
}
