// Which text a check speaks of (2026-12-22). The server says `stale` for the text it held when it answered, and the
// text on screen moves on by typing and by saves. So the words of every answer are noted as it arrives, before the
// saver puts a newer text in the same object.

import type { SocialSlotDetail } from "../api";

const TAG_LINE = /^\s*#\p{L}[\p{L}\p{N}_]*(\s+#\p{L}[\p{L}\p{N}_]*)*\s*$/u;
/** The words a check speaks of, as the server compares them (social_sources.text_hash): lines of only hashtags do not count. */
export const wordsOf = (text: string): string => text.split("\n").filter((line) => !TAG_LINE.test(line)).join("\n").trimEnd();

interface Checked {
  /** The words the server held when it answered. */
  seen: string;
  /** The words the last finished check read; null when the server only said they are others. */
  read: string | null;
}
const notes = new WeakMap<SocialSlotDetail, Checked>();

/** Note what *answer*, just read, says of its check; *slot* is the post on screen that takes it over. */
export function noteChecked(answer: SocialSlotDetail, slot: SocialSlotDetail = answer): Checked {
  const seen = wordsOf(answer.draft?.text ?? "");
  const note = { seen, read: answer.check && !answer.check.stale ? seen : null };
  notes.set(slot, note);
  return note;
}

export const checkedOf = (slot: SocialSlotDetail): Checked => notes.get(slot) ?? noteChecked(slot);
