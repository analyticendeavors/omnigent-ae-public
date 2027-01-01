// What the Videos views ask of the page they stand on (2026-12-31): the Admin Center reads `/v1/ae/videos` through
// the extension bridge (admin.ts), the co-host's page its own `/ae-streams/api/blog` (streams/videosAdapter.ts).

import type { AnswerBody, PictureKind, VideoRow, VideosList } from "./model";

export interface VideosAdapter {
  /** The other person who can answer. */
  other: "Reid" | "Steve";
  /** Null while the card is off, or on a server from before it. */
  list(): Promise<VideosList | null>;
  read(slug: string): Promise<VideoRow>;
  answer(slug: string, body: AnswerBody): Promise<VideoRow>;
  /** An address the page may show; *progress* counts the parts where it comes in parts. FileMoved: the server has another picture by now. */
  picture(row: VideoRow, kind: PictureKind, progress?: (done: number, total: number) => void): Promise<string>;
  /** Throw away a picture that did not draw, so the next ask reads it anew. */
  drop?(row: VideoRow, kind: PictureKind): void;
  /** The page goes away: free every picture. */
  close?(): void;
  describe(error: unknown): string;
  /** The current row of a 409, null for any other error. */
  conflict(error: unknown): VideoRow | null;
  status(error: unknown): number | null;
}
