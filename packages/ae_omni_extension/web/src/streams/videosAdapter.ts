// The co-host's page's blog post adapter (2026-12-31): `/ae-streams/api/blog` with the page's own cookie, AE posts
// only. A picture is an address on this same origin, which the page's CSP admits.

import { withTimeout } from "../requestTimeout";
import type { VideosAdapter } from "../videos/adapter";
import { conflictRow, listOf, type VideoRow } from "../videos/model";
import { API, type StreamsDeps, StreamsError } from "./adapter";
import { ShortsSiteError, siteCall } from "./shortsAdapter";

export function streamsVideosAdapter(deps: Omit<StreamsDeps, "onViewer">): VideosAdapter {
  const { call, post } = siteCall(deps);
  const at = (slug: string): string => `/blog/${encodeURIComponent(slug)}`;
  const status = (error: unknown): number | null => (error instanceof StreamsError ? error.status : null);
  return {
    other: "Reid",
    list: async () => {
      try {
        return listOf(await withTimeout(call("/blog")));
      } catch (error) {
        if (status(error) === 404) return null;
        throw error;
      }
    },
    read: async (slug) => (await withTimeout(call<{ video: VideoRow }>(at(slug)))).video,
    answer: async (slug, body) => (await withTimeout(post<{ video: VideoRow }>(`${at(slug)}/answer`, body))).video,
    picture: (row, kind) => Promise.resolve(`${API}${at(row.slug)}/${kind}.webp?v=${encodeURIComponent(row.pictures[kind]?.sha256 ?? "")}`),
    describe: (error) => (error instanceof Error ? error.message : "Request failed"),
    conflict: (error) => (error instanceof ShortsSiteError && error.status === 409 ? conflictRow(error.body) : null),
    status,
  };
}
