// What a new post may be (2026-12-04; the screen itself is social/newPost.ts since 2026-12-22): its kinds, the pages
// each may go to, the suggested time, the body POST /social/new takes, and the picture upload.
//
// A picture is uploaded only once the post exists: the extension bridge caps a message at 32,768
// characters, so it goes in 24,000-character base64 parts (POST /social/upload-picture), in
// order. The server checks the header again and stores it as the post's chosen picture, "Your picture".
// A post goes at most 28 days out, the span the view lists; an own post needs its text or a topic.

import type { ExtensionContext } from "@omnigent/extension-sdk";
import { type SocialAskExtras, type SocialNewPost, type SocialSlot, uploadSocialPicturePart } from "./api";
import { addDays, type DayKey, dayKeyOf } from "./calendar";
import { countChars, LIMIT } from "./social/postText";
import { CHANNEL_NAMES } from "./socialWords";

/** Base64 characters per upload part: a multiple of 4, under the bridge's 32,768 cap with the JSON around it. */
export const PART_CHARS = 24_000;
/** The server's limit on a picture (social_visual.MAX_BYTES). */
export const MAX_PICTURE_BYTES = 3 * 1024 * 1024;
/** How far ahead the server plans a new post: the 28 days the view lists. */
export const NEW_POST_DAYS = 28;
const DAY = 86_400_000;

export type NewKind = SocialNewPost["kind"];
export type Where = "ae-li" | "hc-li" | "ae-yt" | "hc-yt";

export const KINDS: Array<[NewKind, string]> = [
  ["own", "Own post"],
  ["expert", "Expert"],
  ["tool", "Tool"],
  ["video", "Promote a video"],
];

/** "AE page", "HC page", "AE YouTube", "HC YouTube": where a post goes. */
export function whereLabel(where: Where): string {
  const [channel, site] = where.split("-");
  return `${CHANNEL_NAMES[channel] ?? channel.toUpperCase()} ${site === "li" ? "page" : "YouTube"}`;
}

export const whereOf = (where: Where): { channel: "ae" | "hc"; platform: SocialSlot["platform"] } => ({
  channel: where.startsWith("hc") ? "hc" : "ae",
  platform: where.endsWith("li") ? "linkedin" : "yt_community",
});

/**
 * The Where choices a kind allows: expert and tool posts go on LinkedIn only, and a video's
 * promotion goes on that video's channel only.
 */
export function wheresFor(kind: NewKind, videoChannel: "ae" | "hc" | null): Where[] {
  const all: Where[] = ["ae-li", "hc-li", "ae-yt", "hc-yt"];
  if (kind === "expert" || kind === "tool") return all.filter((w) => w.endsWith("li"));
  if (kind === "video" && videoChannel) return all.filter((w) => w.startsWith(videoChannel));
  return all;
}

/** UTC milliseconds of *hour*:*minute* on *day*'s wall clock in *tz* (two passes cover a DST edge). */
export function zonedMs(day: DayKey, hour: number, minute: number, tz: string): number {
  const [y, m, d] = day.split("-").map(Number);
  const wall = Date.UTC(y, m - 1, d, hour, minute);
  const offset = (ms: number): number => {
    try {
      const parts: Record<string, string> = {};
      for (const p of new Intl.DateTimeFormat("en-US", {
        timeZone: tz,
        hourCycle: "h23",
        year: "numeric",
        month: "2-digit",
        day: "2-digit",
        hour: "2-digit",
        minute: "2-digit",
      }).formatToParts(ms)) {
        parts[p.type] = p.value;
      }
      return Date.UTC(+parts.year, +parts.month - 1, +parts.day, +parts.hour, +parts.minute) - ms;
    } catch {
      return -new Date(ms).getTimezoneOffset() * 60_000;
    }
  };
  let guess = wall - offset(wall);
  guess = wall - offset(guess);
  return guess;
}

/**
 * Where When starts: 9:00 AM on the next day, from tomorrow, that holds no planned or posted
 * post (on the rules' clock), within the server's 28 days; tomorrow when every day is taken.
 */
export function nextFreeDay(slots: SocialSlot[], tz: string, now: number): number {
  const busy = new Set(slots.filter((s) => s.state !== "skipped").map((s) => dayKeyOf(Date.parse(s.due), tz)));
  const today = dayKeyOf(now, tz);
  for (let n = 1; n < NEW_POST_DAYS; n++) {
    const day = addDays(today, n);
    if (!busy.has(day)) return zonedMs(day, 9, 0, tz);
  }
  return zonedMs(addDays(today, 1), 9, 0, tz);
}

/** The picture's type from its first bytes (never its name), or null when it is not a JPEG or PNG. */
export function pictureType(bytes: Uint8Array): "image/jpeg" | "image/png" | null {
  if (bytes.length >= 3 && bytes[0] === 0xff && bytes[1] === 0xd8 && bytes[2] === 0xff) return "image/jpeg";
  const png = [0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a];
  if (bytes.length >= 8 && png.every((b, i) => bytes[i] === b)) return "image/png";
  return null;
}

/** Why a picture cannot be uploaded, or null when it can. */
export function pictureProblem(bytes: Uint8Array): string | null {
  if (!pictureType(bytes)) return "That file is not a JPEG or PNG. Save it as one and choose it again.";
  if (bytes.length > MAX_PICTURE_BYTES) return `That picture is ${(bytes.length / 1048576).toFixed(1)} MB; the limit is 3 MB.`;
  return null;
}

export function toBase64(bytes: Uint8Array): string {
  let text = "";
  for (let i = 0; i < bytes.length; i += 0x8000) text += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
  return btoa(text);
}

/** The upload's parts: every one PART_CHARS long but the last. */
export function splitParts(b64: string, size = PART_CHARS): string[] {
  const parts: string[] = [];
  for (let i = 0; i < b64.length; i += size) parts.push(b64.slice(i, i + size));
  return parts.length ? parts : [""];
}

/** A random id for one upload, sent with each of its parts, so two uploads never mix. */
export function uploadToken(): string {
  const bytes = new Uint8Array(12);
  crypto.getRandomValues(bytes);
  return [...bytes].map((b) => b.toString(16).padStart(2, "0")).join("");
}

import { withTimeout } from "./requestTimeout";

export { REQUEST_TIMEOUT_MS, RequestTimeout, withTimeout } from "./requestTimeout";

/**
 * Send *bytes* part by part in order; *progress* hears each part land. Answers what the last part got. One part
 * failing ends it; the caller says what to do. Every call is a new upload (a new token).
 */
export async function sendParts<T>(
  bytes: Uint8Array,
  send: (part: { token: string; part: number; parts: number; data: string }) => Promise<T>,
  progress: (done: number, total: number) => void,
): Promise<T> {
  const parts = splitParts(toBase64(bytes));
  const token = uploadToken();
  progress(0, parts.length);
  let last: T | undefined;
  for (let part = 0; part < parts.length; part++) {
    last = await withTimeout(send({ token, part, parts: parts.length, data: parts[part] }));
    progress(part + 1, parts.length);
  }
  return last as T;
}

/** Send *bytes* as the picture of the saved post *id*. */
export async function uploadPicture(context: ExtensionContext, id: string, bytes: Uint8Array, progress: (done: number, total: number) => void): Promise<void> {
  await sendParts(bytes, (part) => uploadSocialPicturePart(context, { id, ...part }), progress);
}

export interface ComposerState {
  kind: NewKind;
  where: Where;
  due: number;
  text: string;
  tool: string | null;
  video: { id: string; channel: "ae" | "hc" } | null;
  /** Draft it for me: the one-line topic the box drafts an own post from (empty: none). */
  topic?: string;
  /** A picture of Reid's own is chosen: the box then drafts the text only. */
  ownPicture?: boolean;
}

/** The longest topic the box takes (the server's MAX_REQUEST_TOPIC). */
export const MAX_TOPIC = 200;

/** True when the box would make pictures as well: a LinkedIn post with no picture of Reid's. */
export const draftsPictures = (state: ComposerState): boolean => whereOf(state.where).platform === "linkedin" && !state.ownPicture;

/** True when saving *state* asks the box for a draft: an own post with a topic and no text. */
export const drafting = (state: ComposerState): boolean => state.kind === "own" && !state.text.trim() && !!(state.topic ?? "").trim();

/** Why the box would refuse a topic, or null. Control and format characters (zero-width spaces, joiners) count. */
export function topicProblem(topic: string): string | null {
  if (topic.length > MAX_TOPIC) return `Keep the topic to ${MAX_TOPIC} characters.`;
  return /[\p{Cc}\p{Cf}]/u.test(topic) ? "Keep the topic to one line of plain text." : null;
}

/** The longest idea the box takes (the contract's `note`). */
export const MAX_NOTE = 2000;

/**
 * How an idea travels: one short line as the topic, as it always did; anything longer, or over more lines, as the
 * note, and the server makes the topic from it. Tabs and invisible characters that come along with pasted text are
 * taken out of a note, since the server refuses them. A string says why the idea cannot go.
 */
export function ideaFields(raw: string): { topic: string } | { note: string } | string {
  const idea = raw.trim();
  if (idea.length <= MAX_TOPIC && !/[\r\n\t\u2028\u2029]/.test(idea)) return topicProblem(idea) ?? { topic: idea };
  const note = idea.replace(/\r\n?|[\u2028\u2029]/g, "\n").replace(/\t/g, "  ").replace(/[^\P{C}\n]/gu, "").trim();
  if (countChars(note) > MAX_NOTE) return `The idea is ${countChars(note).toLocaleString("en-US")} characters; the box takes ${MAX_NOTE.toLocaleString("en-US")}. Shorten it first.`;
  return note ? { note } : "Type your idea first. The box drafts the post from it.";
}

/** The body POST /social/new takes, or why it cannot be sent yet. Only the Draft button
 *  (*draft*) sends the topic: Add to plan and Post now save the text alone. *extras*: the idea's fields, its pictures and the picture kind, for a server that takes them. */
export function newPostBody(state: ComposerState, now: number, draft = false, extras?: SocialAskExtras & { pictures: boolean }): SocialNewPost | string {
  if (state.kind === "tool" && !state.tool) return "Pick the tool to promote.";
  if (state.kind === "video" && !state.video) return "Pick the video to promote.";
  if (!(state.due > now)) return "Pick a time after now.";
  if (state.due > now + NEW_POST_DAYS * DAY) return `Pick a time at most ${NEW_POST_DAYS} days ahead, the span the list shows.`;
  const topic = (state.topic ?? "").trim();
  const asking = draft && drafting(state);
  if (state.kind === "own" && !state.text.trim() && !asking) {
    return topic ? "Write the post's text first, or press Draft it for me to have the box write it." : "Write the post's text first, or type an idea and press Draft it for me.";
  }
  const idea = asking ? (extras ? ideaFields(state.topic ?? "") : (topicProblem(topic) ?? { topic })) : {};
  if (typeof idea === "string") return idea;
  if (countChars(state.text) > LIMIT) return `The text is over ${LIMIT.toLocaleString("en-US")} characters; shorten it first.`;
  const { channel, platform } = whereOf(state.where);
  const body: SocialNewPost = { kind: state.kind, platform, channel, due: new Date(state.due).toISOString(), text: state.text };
  if (state.kind === "tool" && state.tool) body.tool = state.tool;
  if (state.kind === "video" && state.video) body.video_id = state.video.id;
  if (asking) Object.assign(body, { text: "", pictures: draftsPictures(state) }, idea, extras);
  return body;
}

/** The videos a post can promote: every upload the view knows, newest first, one row each. */
export function videoChoices(slots: SocialSlot[]): Array<{ id: string; channel: "ae" | "hc"; title: string }> {
  const seen = new Map<string, { id: string; channel: "ae" | "hc"; title: string; due: number }>();
  for (const slot of slots) {
    if (!["video", "short", "live"].includes(slot.kind) || !slot.anchor || !slot.channel || seen.has(slot.anchor)) continue;
    seen.set(slot.anchor, { id: slot.anchor, channel: slot.channel, title: slot.title ?? slot.anchor, due: Date.parse(slot.due) });
  }
  return [...seen.values()].sort((a, b) => b.due - a.due).map(({ id, channel, title }) => ({ id, channel, title }));
}
