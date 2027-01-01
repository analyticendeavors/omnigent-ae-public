// The server calls of a stream's YouTube details and of the channel report (2026-12-31): `/v1/ae/videos/streams` and
// `/v1/ae/videos/report`. An interface, so the tests and the page read the same way. Only the Admin Center has these.

import type { ExtensionContext } from "@omnigent/extension-sdk";
import { AeRequestError, describeError } from "../api";
import { videosCalls } from "./checksAdmin";
import { type Content, streamOf, type StreamView } from "./details";
import { type Report, reportOf } from "./reportModel";

export type StreamClick = "draft" | "dismiss" | "reopen";
export interface PublishSend extends Content {
  rev: number;
  sha256: string;
}
export interface DetailsAdapter {
  /** Null when the server knows no such stream, or is from before these routes. */
  read(video: string): Promise<StreamView | null>;
  /** Each answers with the stream as the server holds it after; null when the answer did not carry it. */
  click(video: string, what: StreamClick, rev: number): Promise<StreamView | null>;
  publish(video: string, send: PublishSend): Promise<StreamView | null>;
  /** The newest report without *date*; null when there is none. */
  report(date?: string, part?: number): Promise<Report | null>;
  describe(error: unknown): string;
  /** The stream as a 409 carries it, under `state`; null for any other error. */
  conflict(error: unknown): StreamView | null;
  status(error: unknown): number | null;
}

export function adminDetailsAdapter(context: ExtensionContext): DetailsAdapter {
  const { call, status, orNull } = videosCalls(context, "/v1/ae/videos");
  const at = (video: string): string => `/streams/${encodeURIComponent(video)}`;
  return {
    read: (video) => orNull(async () => streamOf(await call("GET", at(video)))),
    click: async (video, what, rev) => streamOf(await call("POST", `${at(video)}/${what}`, { rev })),
    publish: async (video, send) => streamOf(await call("POST", `${at(video)}/publish`, send)),
    report: (date, part = 1) => orNull(async () => reportOf(await call("GET", `/report${date ? `?date=${encodeURIComponent(date)}&part=${part}` : ""}`))),
    describe: describeError,
    conflict: (error) => (error instanceof AeRequestError && error.status === 409 ? streamOf((error.body as { state?: unknown } | null)?.state) : null),
    status,
  };
}
