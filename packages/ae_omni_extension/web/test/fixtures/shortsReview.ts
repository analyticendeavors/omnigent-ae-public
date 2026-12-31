// A Shorts review stream for the tests and the screenshot harness (2026-12-19): the state the voted mockups drew.
// c08 is approved with its title and Who speaks ticked; c07 is approved with its first title but Who speaks is
// not ticked (row 4 is a low guess at 0:12); c03 and c02 are not reviewed; no host is set; one publish was refused.

import type { Clip, Row, StreamView } from "../../src/shortsReview/model";

const START = 1960;

function rows(lowAt: number | null, total = 12): Row[] {
  return Array.from({ length: total }, (_, i) => {
    const low = lowAt === i + 1;
    const at = START + i * 4;
    return {
      row: i + 1,
      t: `${Math.floor(at / 60)}:${String(at % 60).padStart(2, "0")}`,
      line: low ? "Again, this is the best tool for making sure that you run it, and that you can make it work for yourself." : `Line ${i + 1} of the clip.`,
      speaker: i % 3 === 0 ? "reid" : "sam",
      confidence: low ? "low" : i % 5 === 4 ? "medium" : "high",
      low,
    };
  });
}

export function clip(cid: string, rank: number, over: Partial<Clip> = {}): Clip {
  return {
    cid,
    rank,
    start_s: START,
    length_s: 48,
    hook: "Run it once by hand, then make it a workflow.",
    description: "Build it in chat first. Then turn it into a workflow you can audit.",
    tags: ["agents", "workflows", "automation"],
    hashtags: ["#shorts", "#ai", "#data"],
    titles: ["Build It in Chat, Make It a Workflow, Then Audit It", "Make a Workflow Out of Any Repeated Agent Task", "The First Run Is Only the Foundation"],
    qa_line: "QA pass: faces match names in every still.",
    qa_pass: true,
    banner: { a: "Workflow Recipe", b: "Run It, Then Audit It" },
    cast: [
      { key: "sam", name: "Sam Rivera" },
      { key: "reid", name: "Reid" },
    ],
    rows: rows(null),
    rows_total: 12,
    preview: { file: `${cid}-preview.mp4`, sha256: `${cid}`.padEnd(64, "a") },
    stills: { file: `${cid}-stills.png`, sha256: `${cid}`.padEnd(64, "b") },
    youtube_id: null,
    fixes_used: 0,
    not_drawn: null,
    ...over,
  };
}

export function streamView(over: Partial<StreamView> = {}): StreamView {
  const clips = [
    clip("c08", 1, { banner: { a: "Agent Habits", b: "Small Steps First" } }),
    clip("c07", 2, { rows: rows(4) }),
    clip("c03", 3, { banner: { a: "Audit Trail", b: "Every Run Logged" } }),
    clip("c02", 4, { banner: { a: "Chat to Code", b: "Keep the Prompt" } }),
  ];
  const media = Object.fromEntries(clips.map((c) => [c.cid, { preview: { sha256: c.preview!.sha256, size: 900_000 }, stills: { sha256: c.stills!.sha256, size: 200_000 } }]));
  return {
    video: "L1u1lLLrd9s",
    channel: "ae",
    title: "Beyond Chat: Repeatable Agent Workflows",
    made_at: "2026-12-17T18:00:00Z",
    clips: 4,
    approved: 2,
    state: "refused",
    last_reply: "not ready to publish: set the host before approving a clip; c07: tick Who speaks",
    rev: 7,
    packet: {
      version: 1,
      video: "L1u1lLLrd9s",
      channel: "ae",
      title: "Beyond Chat: Repeatable Agent Workflows",
      stream_url: "https://youtube.com/watch?v=L1u1lLLrd9s",
      made_at: "2026-12-17T18:00:00Z",
      host_default: null,
      clips,
      not_shown: Array.from({ length: 6 }, (_, i) => ({ cid: `c1${i}`, reason: "lower score" })),
      chapters: { status: "ok", reason: null, text: "00:00 Intro\n03:10 Build it in chat" },
      corrections: { status: "ok", count: 0, changes: [], too_many: false },
      takeaways: { status: "ok", reason: null, text: "Run it by hand first." },
    },
    decisions: {
      host: null,
      clips: {
        c08: { approved: true, title: "Make a Workflow Out of Any Repeated Agent Task", speakers_ok: true },
        c07: { approved: true, title: "Build It in Chat, Make It a Workflow, Then Audit It", speakers_ok: false },
      },
      chapters: { approved: false, text: "" },
      captions: { approved: false },
      comment: { approved: false, text: "" },
    },
    uploaded: [],
    media,
    media_deleted: false,
    fixes: {},
    jobs: [],
    history: [],
    note: null,
    ...over,
  };
}
