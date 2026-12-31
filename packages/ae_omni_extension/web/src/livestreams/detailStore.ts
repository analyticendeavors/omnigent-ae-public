// What the streams screen holds of each stream (2026-12-21, review round 1): one record per stream with its detail,
// the row it belongs to, the read and the write that are out, and why the last read failed. The parts were separate
// maps, and an answer could land in one without the others knowing. Every answer now goes through `take`, which
// decides whether it is the newest word on that stream, says that the card is off, or is dropped. The rules:
// - A read never runs beside a write. One that was out when the write started is dropped, and one asked for during it
//   waits; a write that lands answers with the newest detail, so the read is only made after a write that failed, or
//   when the row got another guest meanwhile: then the write's answer may still hold the old one, and is not shown.
// - A stream whose row says something else than the detail held is stale: it shows the row's facts at once (and
//   nothing of another guest's), and is read again when it is next shown.
// - An off answer drops every record, and nothing asked before it is kept.
// Only one write is out at a time, for all streams.

import { applyLocal, type Field, type FieldValue, isOff, type LivestreamsOff, rowOf, type Slot, type SlotDetail } from "./model";

export type DetailAnswer = SlotDetail | LivestreamsOff;

export interface DetailSource {
  slot(key: string): Promise<DetailAnswer>;
  set(key: string, field: Field, value: FieldValue): Promise<DetailAnswer>;
  describe(error: unknown): string;
}

export interface DetailEvents {
  /** A read ended, with or without an answer that was kept. */
  changed(): void;
  /** The server's newest detail of a stream, so its row too. */
  row(detail: SlotDetail): void;
  /** The server says the card is off; the records are already dropped. */
  off(): void;
}

/** What became of a write: the server's detail, its refusal, or nothing (the card went off meanwhile). */
export type WriteResult = { kind: "saved"; detail: SlotDetail } | { kind: "failed"; error: string } | { kind: "off" };

interface Read {
  /** The row changed while this read was out, so its answer may be older than the row. */
  overtaken: boolean;
}

interface Held {
  detail: SlotDetail | null;
  /** The row's facts, as last told by the schedule or by a detail. */
  facts: string;
  /** The row's guest, from the same word; undefined until the row was told. */
  guest: string | null | undefined;
  /** The row said something new since the detail was read. */
  stale: boolean;
  error: string | null;
  read: Read | null;
  /** The write that is out, with the detail to go back to, and whether the row got another guest since it was sent. */
  write: { before: SlotDetail | null; otherGuest: boolean } | null;
  /** A read is owed once the write has ended. */
  again: boolean;
}

export interface DetailStore {
  detail(key: string): SlotDetail | null;
  error(key: string): string | null;
  /** A write is out. */
  busy(): boolean;
  /** The schedule was read: the streams whose row changed are stale. */
  rows(slots: readonly Slot[]): void;
  /** Read the stream (again). */
  read(key: string): void;
  /** Read the stream unless what is held still stands. */
  need(key: string): void;
  /** Show *value* at once and send it; null when another write is out. */
  write(key: string, field: Field, value: FieldValue): Promise<WriteResult> | null;
  /** Forget everything, also what is still out. */
  clear(): void;
}

const factsOf = (slot: Slot): string => {
  const { steps, ...row } = rowOf(slot as SlotDetail);
  return JSON.stringify([row, (steps ?? []).map((step) => [step.id, step.label, step.status])]);
};

export function createDetailStore(source: DetailSource, events: DetailEvents): DetailStore {
  let records = new Map<string, Held>();
  let writing: Held | null = null;

  const held = (key: string): Held => {
    let record = records.get(key);
    if (!record) records.set(key, (record = { detail: null, facts: "", guest: undefined, stale: false, error: null, read: null, write: null, again: false }));
    return record;
  };

  const clear = (): void => {
    records = new Map();
  };

  /** The one way in for an answer. *current*: nothing newer was asked or told since it was sent for. */
  const take = (key: string, record: Held, answer: DetailAnswer, current: boolean): "kept" | "off" | "dropped" => {
    if (records.get(key) !== record) return "dropped"; // asked before an off answer
    if (isOff(answer)) {
      clear();
      events.off();
      return "off";
    }
    if (!current) return "dropped";
    Object.assign(record, { detail: answer, facts: factsOf(answer), guest: answer.guest, stale: false, error: null, again: false });
    events.row(answer);
    return "kept";
  };

  const read = (key: string): void => {
    const record = held(key);
    if (record.write) record.again = true;
    if (record.write || record.read) return;
    const mine: Read = { overtaken: false };
    record.read = mine;
    record.again = false;
    const ended = (): void => {
      if (record.read === mine) record.read = null;
    };
    source.slot(key).then(
      (answer) => {
        const newest = record.read === mine;
        // The row changed meanwhile and this answer does not say the same: only a fresh read tells which is newer.
        const behind = newest && mine.overtaken && !isOff(answer) && factsOf(answer) !== record.facts;
        ended();
        if (take(key, record, answer, newest && !behind) === "dropped" && behind && records.get(key) === record) read(key);
        events.changed();
      },
      (error: unknown) => {
        if (records.get(key) === record && record.read === mine) record.error = source.describe(error);
        ended();
        events.changed();
      },
    );
  };

  return {
    detail: (key) => records.get(key)?.detail ?? null,
    error: (key) => records.get(key)?.error ?? null,
    busy: () => writing !== null,
    clear,
    read,
    need: (key) => {
      const record = held(key);
      if (!record.detail || record.stale) read(key);
    },
    rows: (slots) => {
      for (const slot of slots) {
        const record = records.get(slot.key);
        const facts = factsOf(slot);
        if (!record || record.facts === facts) continue;
        record.facts = facts;
        if (record.read) record.read.overtaken = true;
        // Another guest's emails, address and drafts are not this stream's; anything else stays under the new facts.
        const told = (detail: SlotDetail | null): SlotDetail | null => (detail && detail.guest === slot.guest ? { ...detail, ...rowOf(slot as SlotDetail) } : null);
        record.stale = !!record.detail;
        record.detail = told(record.detail);
        if (record.write) {
          record.write.before = told(record.write.before);
          if (record.guest !== slot.guest) record.write.otherGuest = true;
        }
        record.guest = slot.guest;
      }
    },
    write: (key, field, value) => {
      if (writing) return null;
      const record = held(key);
      record.write = { before: record.detail, otherGuest: false };
      if (record.read) record.again = true;
      record.read = null;
      if (record.detail) record.detail = applyLocal(record.detail, field, value);
      writing = record;
      const ended = (): { before: SlotDetail | null; otherGuest: boolean } => {
        const { before, otherGuest } = record.write ?? { before: null, otherGuest: false };
        record.write = null;
        writing = null;
        return { before, otherGuest };
      };
      return source.set(key, field, value).then(
        (answer): WriteResult => {
          const { otherGuest } = ended();
          const became = take(key, record, answer, !otherGuest);
          if (became === "off" || records.get(key) !== record) return { kind: "off" };
          if (became === "dropped") read(key);
          return { kind: "saved", detail: answer as SlotDetail };
        },
        (error: unknown): WriteResult => {
          const { before } = ended();
          if (records.get(key) !== record) return { kind: "off" };
          record.detail = before;
          if (record.again) read(key);
          return { kind: "failed", error: source.describe(error) };
        },
      );
    },
  };
}
