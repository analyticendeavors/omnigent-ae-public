// The livestream schedule in the Social tab (2026-12-11, Social tab plan PR 4): the model's words and squares
// from contract-shaped fixtures, every tick's POST and its rollback, taking a hand-set value back with null,
// text-only drawing of everything the server or a guest wrote, the link allow-list, 404 read as off, the
// keyboard path and the layout's width modes. Names here are invented.
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { ExtensionContext } from "@omnigent/extension-sdk";

import css from "../src/style.css?raw";
import { fetchLivestreams, setLivestreamField } from "../src/api";
import { CARD_SETTINGS_EVENT } from "../src/board";
import { activateLivestreams, adminAdapter, deactivateLivestreams, installGearMenu, livestreamsExtras, livestreamsSection, livestreamsTile, siteSubline } from "../src/livestreams/card";
import { DASH, getSummary, resetSummary, summaryChips } from "../src/socialSummary";
import {
  type Adapter,
  type Field,
  type FieldValue,
  type LivestreamList,
  type Slot,
  type SlotDetail,
  type Step,
  defaultKey,
  guestCell,
  guestName,
  setByText,
  orderSlots,
  rowWord,
  safeHref,
  squareClass,
  stepName,
  summaryBlocks,
  toggleValue,
} from "../src/livestreams/model";
import { createSchedule, modeFor, type Schedule, type SkipResult } from "../src/livestreams/view";
import { youtubeHref } from "../src/livestreams/model";
import { streamsAdapter } from "../src/streams/adapter";

const LABELS: Record<Step["id"], string> = {
  guest: "Guest booked",
  content: "Content in",
  test: "Equipment test",
  event: "YouTube event",
  host: "Host set",
  promo: "LinkedIn promo",
  wrapup: "Wrap-up",
};

function steps(statuses: Partial<Record<Step["id"], Step["status"]>> = {}): Step[] {
  return (Object.keys(LABELS) as Step["id"][]).map((id) => ({ id, label: LABELS[id], status: statuses[id] ?? "todo" }));
}

function slot(key: string, fields: Partial<Slot> = {}): Slot {
  const [, channel, y, m, d] = /^(ae|hc)-(\d{4})-(\d{2})-(\d{2})$/.exec(key)!;
  return {
    key,
    channel: channel as Slot["channel"],
    date: `${y}-${m}-${d}`,
    weekday: channel === "hc" ? "Fri" : "Thu",
    start: "9:30 AM PT",
    days: 7,
    guest: "Pat Example",
    title: "Lakehouse basics",
    state: "booked",
    dim: false,
    steps: steps({ guest: "done" }),
    next: "Content in, Steve's post",
    ...fields,
  };
}

const LIST = (): LivestreamList => ({
  read_at: "2026-12-10T17:00:00Z",
  stale: false,
  error: null,
  site_url: "https://streams.example.com/",
  slots: [
    slot("hc-2026-12-11", { days: 1, state: "skipped", dim: true, guest: null, next: "Skipped", steps: steps({ guest: "na", content: "na" }) }),
    slot("ae-2026-12-17", { days: 7, guest: "Pat Example", steps: steps({ guest: "done", content: "due", test: "done" }) }),
    slot("hc-2026-11-27", { days: -13, state: "wrapup", guest: "Sam Sample", next: "Blog post pending", steps: steps({ guest: "done", wrapup: "due" }) }),
    slot("hc-2026-12-25", { days: 15, state: "no_guest", guest: null, next: "Book guest or skip", steps: steps({ guest: "late" }) }),
    slot("ae-2026-12-31", { days: 21, state: "skipped", dim: true, guest: null, next: "Skipped", steps: steps({ guest: "na" }) }),
  ],
});

function detail(base: Slot, fields: Partial<SlotDetail> = {}): SlotDetail {
  return {
    ...base,
    guest_email: null,
    youtube_url: "https://www.youtube.com/watch?v=abc123DEF45",
    host: "joint",
    fields: {
      host: { value: "joint", source: "pipeline" },
      skip: { value: false, source: "pipeline" },
      contentRequestSent: { value: false, source: "pipeline" },
      contentReceived: { value: false, source: "pipeline" },
      equipmentTest: { value: false, source: "pipeline" },
      linkedinReidPosted: { value: false, source: "pipeline" },
      linkedinStevePosted: { value: false, source: "pipeline" },
      adRun: { value: false, source: "pipeline" },
      blogPublished: { value: false, source: "pipeline" },
    },
    equipment_test_date: "2026-12-15",
    event_found: true,
    streamyard_found: false,
    drafts: { reid: "Reid's draft text", steve: "Steve's draft text" },
    content_request_template: "Hi, could you send your content?",
    equipment_test_template: "Shall we test equipment on Tuesday?",
    content_deadline: "2026-12-12",
    email: { summary: "Guest confirmed.", last_reply_at: "2026-12-09T15:00:00Z", messages: [], clipped: 0 },
    ...fields,
  };
}

/** A fake adapter: slot() answers from *details*, set() answers with *setAnswer* or fails. */
function fakeAdapter(details: Record<string, SlotDetail>, list: LivestreamList = LIST()) {
  const set = vi.fn(async (key: string, field: Field, value: FieldValue): Promise<SlotDetail> => {
    const before = details[key]!;
    const next = { ...before, fields: { ...before.fields, [field]: { value, source: "override" as const, by: "Reid" } } };
    details[key] = next;
    return next;
  });
  const adapter: Adapter = {
    list: vi.fn(async () => list),
    slot: vi.fn(async (key: string) => {
      const found = details[key];
      if (!found) throw new Error("No such stream");
      return found;
    }),
    set,
    copy: vi.fn(async () => true),
    open: vi.fn(async () => undefined),
    describe: (error: unknown) => (error instanceof Error ? error.message : String(error)),
  };
  return { adapter, set };
}

const settle = async () => {
  for (let i = 0; i < 6; i += 1) await new Promise((resolve) => setTimeout(resolve, 0));
};
const all = (node: ParentNode, sel: string) => [...node.querySelectorAll<HTMLElement>(sel)];
const tickOf = (node: ParentNode, label: string) =>
  all(node, ".ls-tick").find((t) => t.querySelector(".ls-lbl")?.textContent === label) as HTMLButtonElement;
const buttonOf = (node: ParentNode, label: string) =>
  all(node, "button").find((b) => (b.getAttribute("aria-label") ?? b.textContent) === label) as HTMLButtonElement;

let schedule: Schedule | null = null;

async function mount(details: Record<string, SlotDetail>, width = 1400, list: LivestreamList = LIST()) {
  const fake = fakeAdapter(details, list);
  schedule = createSchedule({ adapter: fake.adapter });
  document.body.append(schedule.root);
  schedule.setWidth(width);
  schedule.setList(list, null);
  await settle();
  return { ...fake, root: schedule.root };
}

beforeEach(() => {
  document.body.replaceChildren();
});

afterEach(() => {
  schedule?.stop();
  schedule = null;
});

describe("the model's words and squares", () => {
  it("colours each square by its status and names it for a screen reader", () => {
    expect(["done", "due", "late", "todo", "na"].map((s) => squareClass(s as Step["status"]))).toEqual(["ok", "due", "late", "", "na"]);
    expect(stepName({ id: "content", label: "Content in", status: "due" })).toBe("Content in: due");
    expect(stepName({ id: "promo", label: "LinkedIn promo", status: "todo" })).toBe("LinkedIn promo: to do");
    expect(stepName({ id: "wrapup", label: "Wrap-up", status: "na" })).toBe("Wrap-up: not needed");
  });

  it("writes the guest, or the state word, in the slot's tone", () => {
    const [skipped, booked, wrapup, empty, skippedLater] = LIST().slots as [Slot, Slot, Slot, Slot, Slot];
    expect(guestCell(booked)).toMatchObject({ text: "Pat Example", tone: "" });
    expect(guestCell(empty)).toMatchObject({ text: "No guest", tone: "late" });
    expect(guestCell(skippedLater)).toMatchObject({ text: "No guest", tone: "muted" });
    expect(guestCell(skipped).tone).toBe("muted");
    expect(guestCell(slot("ae-2027-01-28", { state: "placeholder", guest: null }))).toMatchObject({ text: "No guest", full: "No guest, only a placeholder on the calendar", tone: "muted" });
    expect(guestCell(wrapup).text).toBe("Sam Sample");
    // Booked, with no name in the schedule: not an empty slot.
    expect(guestCell(slot("ae-2027-01-28", { guest: null }))).toMatchObject({ text: "Guest not named", tone: "" });
  });

  it("draws a state word it does not know as an empty, muted slot", () => {
    const odd = slot("ae-2027-02-04", { state: "rescheduled" as Slot["state"], guest: null, steps: steps() });
    expect(guestCell(odd)).toMatchObject({ text: "No guest", tone: "muted" });
    // "canceled" was dropped by the server on 2026-12-11; an old answer still carrying it reads the same way.
    expect(guestCell(slot("ae-2027-02-11", { state: "canceled" as Slot["state"], guest: "Lee Late", dim: true }))).toMatchObject({ text: "Lee Late", tone: "muted" });
  });

  it("ends each row with one word", () => {
    const late = { steps: steps({ guest: "done", test: "late" }) };
    const words: Array<[Partial<Slot>, string, string]> = [
      [{ open: ["content", "test", "host"], ...late }, "3 open", "late"],
      [{ open: ["content"], steps: steps({ content: "due" }) }, "1 open", "due"],
      [{ open: [] }, "On track", "muted"],
      [{ state: "no_guest", guest: null, steps: steps({ guest: "late" }) }, "Book", "late"],
      [{ state: "placeholder", guest: null, steps: steps({ guest: "due" }) }, "Book", "due"],
      [{ state: "no_guest", guest: null, steps: steps() }, "Later", "muted"],
      [{ state: "wrapup", days: -3, open: [] }, "Wrap up", "muted"],
      [{ state: "skipped", dim: true }, "Skipped", "muted"],
      [{ state: "done", dim: true, days: -9 }, "Done", "muted"],
      [{ state: "canceled" as Slot["state"] }, "Canceled", "muted"],
    ];
    for (const [fields, text, tone] of words) expect(rowWord(slot("ae-2027-01-28", fields)), text).toEqual({ text, tone });
  });

  it("puts the wrap-up first, then the rest by date, and opens on the first upcoming booked stream", () => {
    const order = orderSlots(LIST().slots).map((s) => s.key);
    expect(order).toEqual(["hc-2026-11-27", "hc-2026-12-11", "ae-2026-12-17", "hc-2026-12-25", "ae-2026-12-31"]);
    expect(defaultKey(LIST().slots)).toBe("ae-2026-12-17");
  });

  it("takes a hand-set value back with null, and ticks an unset one", () => {
    expect(toggleValue({ value: true, source: "override", by: "Reid" })).toBeNull();
    expect(toggleValue({ value: false, source: "override", by: "Reid" })).toBeNull();
    expect(toggleValue({ value: false, source: "pipeline" })).toBe(true);
  });
});

describe("the link allow-list", () => {
  it("lets through only https links to the named hosts", () => {
    expect(safeHref("https://outlook.office.com/mail/id/AAA")).toBe("https://outlook.office.com/mail/id/AAA");
    expect(safeHref("https://youtu.be/abc")).toBe("https://youtu.be/abc");
    expect(safeHref("https://studio.youtube.com/video/abc")).toBe("https://studio.youtube.com/video/abc");
    for (const bad of [
      "javascript:alert(1)",
      "http://www.youtube.com/watch?v=abc",
      "https://evil.example.com/",
      "https://youtube.com.evil.example/",
      "https://user:pw\u0040www.youtube.com/", // userinfo before the host
      "https://www.youtube.com:8443/",
      "data:text/html,hi",
      " https://www.youtube.com/\n",
      null,
      42,
    ]) {
      expect(safeHref(bad), String(bad)).toBeNull();
    }
  });
});

describe("drawing", () => {
  it("draws one row per coming stream with seven named squares and one word, the wrap-up first", async () => {
    const booked = LIST().slots[1]!;
    const { root } = await mount({ [booked.key]: detail(booked) });
    const rows = all(root, ".ls-row");
    expect(rows.map((r) => r.dataset.key)).toEqual(["hc-2026-11-27", "ae-2026-12-17", "hc-2026-12-25"]);
    const squares = all(rows[1]!, ".ls-st");
    expect(squares).toHaveLength(7);
    expect(squares[1]!.getAttribute("aria-label")).toBe("Content in: due");
    expect(squares[1]!.classList.contains("is-due")).toBe(true);
    expect(rows.map((r) => r.querySelector(".ls-w")!.textContent)).toEqual(["Wrap up", "On track", "Book"]);
    expect(rows[1]!.classList.contains("is-sel")).toBe(true);
    expect(rows[1]!.getAttribute("aria-current")).toBe("true");
    expect(root.querySelector(".ls-det-title")?.textContent).toBe("Lakehouse basics");
    expect(root.querySelector(".ls-det-facts")?.textContent).toBe("Pat Example");
  });

  it("folds past and skipped streams into one line that opens them in place, and keeps it open across a poll", async () => {
    const booked = LIST().slots[1]!;
    const { root } = await mount({ [booked.key]: detail(booked) });
    const fold = () => root.querySelector<HTMLButtonElement>(".ls-fold")!;
    expect([fold().textContent, fold().getAttribute("aria-expanded")]).toEqual(["2 past or skipped", "false"]);
    fold().focus();
    fold().click();
    expect(fold().getAttribute("aria-expanded")).toBe("true");
    expect(document.activeElement).toBe(fold());
    expect(all(document.getElementById(fold().getAttribute("aria-controls")!)!, ".ls-row").map((r) => r.dataset.key)).toEqual(["hc-2026-12-11", "ae-2026-12-31"]);
    schedule!.setList(LIST(), null);
    await settle();
    expect(all(root, ".ls-row")).toHaveLength(5);
    fold().click();
    expect(all(root, ".ls-row")).toHaveLength(3);
  });

  it("opens the fold for a stream opened inside it, and for one just skipped", async () => {
    const past = LIST().slots[4]!;
    const booked = LIST().slots[1]!;
    const { root, set } = await mount({ [past.key]: detail(past), [booked.key]: detail(booked) });
    set.mockImplementationOnce(async () => detail({ ...booked, state: "skipped", dim: true, next: "Skipped" }));
    buttonOf(root, "Skip this stream").click();
    await settle();
    expect(root.querySelector(".ls-fold")!.textContent).toBe("3 past or skipped");
    expect(root.querySelector(".ls-row.is-sel")!.getAttribute("data-key")).toBe(booked.key);
    root.querySelector<HTMLElement>(".ls-fold")!.click();
    schedule!.select(past.key);
    expect(root.querySelector(".ls-row.is-sel")!.getAttribute("data-key")).toBe(past.key);
  });

  it("shows one channel's streams, and moves to that channel's own stream when the open one is not of it", async () => {
    const booked = LIST().slots[1]!;
    const { root } = await mount({ [booked.key]: detail(booked) });
    schedule!.setFilter("ae");
    expect(all(root, ".ls-row").map((r) => r.dataset.key)).toEqual([booked.key]);
    expect(schedule!.selected()).toBe(booked.key);
    schedule!.setFilter("hc");
    expect(all(root, ".ls-row").map((r) => r.dataset.key)).toEqual(["hc-2026-11-27", "hc-2026-12-25"]);
    expect(schedule!.selected()).toBe("hc-2026-12-25");
    schedule!.setFilter("all");
    expect(all(root, ".ls-row")).toHaveLength(3);
    expect(schedule!.selected()).toBe(booked.key); // nobody chose the HC one: back to the next stream of all
    schedule!.select("hc-2026-12-25");
    schedule!.setFilter("hc");
    schedule!.setFilter("all");
    expect(schedule!.selected()).toBe("hc-2026-12-25"); // a chosen one stays
    schedule!.setList({ ...LIST(), slots: [booked] }, null);
    schedule!.setFilter("hc");
    expect(root.querySelector(".ls-none")!.textContent).toBe("No HC streams in the schedule.");
    expect(root.querySelector(".ls-det")).toBeNull();
  });

  it("offers the site's address to copy only when the server gives an https one", async () => {
    const { adapter, root } = await mount({});
    expect(schedule!.siteUrl()).toBe(LIST().site_url);
    await expect(schedule!.copySite()).resolves.toBe(true);
    expect(adapter.copy).toHaveBeenLastCalledWith(LIST().site_url);
    expect(root.querySelector('.ls-live[role="status"]')?.textContent).toBe("Link copied.");
    schedule!.stop();
    document.body.replaceChildren();
    await mount({}, 1400, { ...LIST(), site_url: null });
    expect(schedule!.siteUrl()).toBeNull();
    await expect(schedule!.copySite()).resolves.toBe(false);
  });

  it("draws markup and markdown links in names, subjects, previews and summaries as text", async () => {
    const evil = '<img src=x onerror="alert(1)"><b>Bold</b> [x](javascript:alert(1))';
    const base = slot("ae-2026-12-17", { guest: evil, title: evil });
    const list = { ...LIST(), slots: [base] };
    const { root } = await mount(
      {
        [base.key]: detail(base, {
          email: {
            summary: `${evil}\n\n- ${evil}`,
            last_reply_at: null,
            messages: [{ at: "2026-12-09T15:00:00Z", direction: "in", subject: evil, preview: evil, web_link: "javascript:alert(1)" }],
            clipped: 0,
          },
        }),
      },
      1400,
      list,
    );
    expect(root.querySelector("img, script, [onerror]")).toBeNull();
    // The page's own <b> elements hold dates only; none holds the guest's "Bold".
    expect(all(root, "b").some((b) => b.textContent === "Bold")).toBe(false);
    expect(all(root, "a").every((a) => a.getAttribute("href")?.startsWith("https://"))).toBe(true);
    expect(all(root, "a").some((a) => a.getAttribute("href")?.includes("javascript"))).toBe(false);
    expect(root.querySelector(".ls-det-title")?.textContent).toBe(evil);
    expect(root.textContent).toContain("[x](javascript:alert(1))");
    // The bad web link drew no Copy link.
    expect(buttonOf(root, "Copy link")).toBeUndefined();
  });

  it("creates no element from markup in the email summary, a template or a draft, shown or copied", async () => {
    // These texts come from a model reading guest mail (PR 3 security review, 2026-12-11).
    const evil = "<img src=x onerror=alert(1)>";
    const base = slot("ae-2026-12-17");
    const list = { ...LIST(), slots: [base] };
    const d = detail(base, {
      content_request_template: `Hi,\n${evil}\nThanks`,
      equipment_test_template: evil,
      drafts: { reid: evil, steve: `Line one\n${evil}` },
      email: { summary: `${evil}\n\n- ${evil}\n- plain`, last_reply_at: null, messages: [], clipped: 0 },
    });
    const { root, adapter } = await mount({ [base.key]: d }, 1400, list);
    // A copy the device refuses shows the text in a box to select: the template, then a draft.
    vi.mocked(adapter.copy).mockResolvedValue(false);
    buttonOf(root, "Copy email: content request").click();
    await settle();
    expect(root.querySelector<HTMLTextAreaElement>(".ls-copytext")!.value).toBe(`Hi,\n${evil}\nThanks`);
    expect(root.querySelector("img, [onerror]")).toBeNull();
    buttonOf(root, "Copy draft: Steve's LinkedIn post").click();
    await settle();
    expect(root.querySelector<HTMLTextAreaElement>(".ls-copytext")!.value).toBe(`Line one\n${evil}`);
    expect(root.querySelector("img, [onerror]")).toBeNull();
    expect(document.querySelector("img, [onerror]")).toBeNull();
    // The summary's paragraph and bullet hold the markup as their text.
    expect(all(root, ".ls-mail-p").some((p) => p.textContent === evil)).toBe(true);
    expect(all(root, ".ls-mail-ul li").map((li) => li.textContent)).toEqual([evil, "plain"]);
  });

  it("states the last reply once: in the summary, on the guest's own email, or in a line when neither says it", async () => {
    const at = "2026-12-09T15:00:00Z";
    const mailOf = (summary: string | null, direction: "in" | "out"): SlotDetail["email"] => ({ summary, last_reply_at: at, messages: [{ at, direction, subject: "Dates", preview: "Hi", web_link: null }], clipped: 0 });
    const cases: Array<[SlotDetail["email"], string[]]> = [
      [mailOf("Last reply from guest: Dec 9.", "out"), ["Last reply from guest: Dec 9."]],
      [mailOf(null, "in"), []],
      [mailOf(null, "out"), ["Last reply from guest: Dec 9."]],
      [{ summary: null, last_reply_at: null, messages: [], clipped: 0 }, ["No emails with the guest yet."]],
    ];
    for (const [email, lines] of cases) {
      const base = slot("ae-2026-12-17");
      const { root } = await mount({ [base.key]: detail(base, { email }) }, 1400, { ...LIST(), slots: [base] });
      expect(all(root, ".ls-mail-p").map((p) => p.textContent)).toEqual(lines);
      schedule!.stop();
      document.body.replaceChildren();
    }
  });

  it("splits a summary into paragraphs and bullet items as nodes", () => {
    expect(summaryBlocks("First line.\n\n- one\n- two\n\nLast.")).toEqual([
      { kind: "p", text: "First line." },
      { kind: "ul", items: ["one", "two"] },
      { kind: "p", text: "Last." },
    ]);
  });

  it("opens allowed links through the adapter with noopener", async () => {
    const booked = LIST().slots[1]!;
    const { root, adapter } = await mount({ [booked.key]: detail(booked) });
    const yt = all(root, "a").find((a) => a.getAttribute("href") === "https://www.youtube.com/watch?v=abc123DEF45")!;
    expect(yt.getAttribute("rel")).toBe("noopener noreferrer");
    expect(yt.getAttribute("target")).toBe("_blank");
    yt.click();
    expect(adapter.open).toHaveBeenCalledWith("https://www.youtube.com/watch?v=abc123DEF45");
  });
});

describe("open tasks", () => {
  const group = (root: HTMLElement, name: string): HTMLElement | undefined =>
    all(root, ".ls-sub").find((node) => node.getAttribute("aria-label") === name);
  const labels = (node: HTMLElement): Array<string | null> => all(node, ".ls-lbl").map((label) => label.textContent);

  it("counts the open tasks on the row and lists the same ones under Open now", async () => {
    const base = slot("ae-2026-12-17", { days: 3, steps: steps({ guest: "done", test: "late", promo: "late" }), open: ["test", "promo-steve"], next: "Equipment test, Steve's post" });
    const d = detail(base);
    for (const field of ["contentRequestSent", "contentReceived", "linkedinReidPosted"]) d.fields[field] = { value: true, source: "pipeline" };
    const { root } = await mount({ [base.key]: d }, 1400, { ...LIST(), slots: [base] });
    const word = root.querySelector<HTMLElement>(".ls-w")!;
    expect([word.textContent, word.className, word.title]).toEqual(["2 open", "ls-w is-late", "Equipment test, Steve's post"]);
    const open = group(root, "Open now")!;
    expect(open.querySelector(".ls-lab")!.textContent).toBe("Open now, 2");
    expect(labels(open)).toEqual(["Equipment test, Dec 15", "Steve's LinkedIn post"]);
    expect(open.textContent).toContain("No test on the calendar");
    const later = group(root, "Later")!;
    expect(labels(later)).toEqual(["YouTube and StreamYard", "Paid promotion", "Blog post"]);
    expect(later.textContent).toContain("YouTube found, StreamYard not yet");
    expect(later.textContent).toContain("after it airs");
    expect(labels(group(root, "Done")!)).toEqual(["Host", "Content request sent", "Content received", "Reid's LinkedIn post"]);
  });

  it("gives a copy button to each open or later task that has a text, and none to a done one", async () => {
    const base = slot("ae-2026-12-17", { open: ["content-request"] });
    const d = detail(base);
    d.fields.linkedinReidPosted = { value: true, source: "override", by: "Reid" };
    const { root } = await mount({ [base.key]: d }, 1400, { ...LIST(), slots: [base] });
    const names = (name: string) => all(group(root, name)!, ".ls-btn").map((b) => b.getAttribute("aria-label"));
    expect(names("Open now")).toEqual(["Copy email: content request"]);
    expect(names("Later")).toEqual(["Copy email: equipment test", "Copy draft: Steve's LinkedIn post"]);
    expect(names("Done")).toEqual([]);
    // The date the content is due shows until it is in.
    expect(group(root, "Later")!.textContent).toContain("Due Dec 12");
  });

  it("opens the paid promotion once the stream has aired, and leaves the blog post pending", async () => {
    const base = slot("ae-2026-12-17", { days: -1, state: "wrapup", steps: steps({ wrapup: "late" }), open: ["paid-promotion"], next: "Paid promotion (blog post pending)" });
    const { root, set } = await mount({ [base.key]: detail(base) }, 1400, { ...LIST(), slots: [base] });
    expect([...group(root, "Open now")!.querySelectorAll(".ls-lbl")].map((node) => node.textContent)).toEqual(["Paid promotion"]);
    expect(group(root, "Not done")!.textContent).toContain("Blog post");
    tickOf(root, "Paid promotion").click();
    expect(set).toHaveBeenCalledWith(base.key, "adRun", true);
  });

  it("puts the host under Open now until one is picked, then under Done", async () => {
    const hostless = slot("ae-2026-12-17", { open: ["host"] });
    const d = detail(hostless, { host: null });
    d.fields.host = { value: null, source: "pipeline" };
    const { root } = await mount({ [hostless.key]: d }, 1400, { ...LIST(), slots: [hostless] });
    expect(labels(group(root, "Open now")!)).toEqual(["Host"]);
    all(root, '.ls-seg [role="radio"]').find((b) => b.textContent === "Steve")!.click();
    expect(group(root, "Open now")).toBeUndefined();
    expect(labels(group(root, "Done")!)).toEqual(["Host"]);
  });

  it("titles a skipped stream with no guest as such, not as a talk whose title is missing", async () => {
    const off = slot("ae-2026-12-31", { state: "skipped", guest: null, title: null, dim: true, open: [] });
    const { root } = await mount({ [off.key]: detail(off) }, 1400, { ...LIST(), slots: [off] });
    schedule!.select(off.key);
    await settle();
    expect(root.querySelector(".ls-det-title")!.textContent).toBe("No guest");
  });

  it("says to book a guest on an empty slot, now or later by its guest step, and lists no wrap-up there", async () => {
    const soon = slot("ae-2026-12-31", { state: "no_guest", guest: null, title: null, open: [], steps: steps({ guest: "late" }) });
    const far = slot("ae-2027-02-11", { state: "no_guest", guest: null, title: null, open: [], steps: steps() });
    const { root } = await mount({ [soon.key]: detail(soon), [far.key]: detail(far) }, 1400, { ...LIST(), slots: [soon, far] });
    expect(root.querySelector(".ls-det-title")!.textContent).toBe("No guest");
    expect(labels(group(root, "Open now")!)).toEqual(["Book a guest"]);
    expect(group(root, "Open now")!.textContent).toContain("Book one soon, or skip this stream");
    expect(root.textContent).not.toContain("Paid promotion");
    schedule!.select(far.key);
    await settle();
    expect(group(root, "Open now")).toBeUndefined();
    expect(labels(group(root, "Later")!)[0]).toBe("Book a guest");
  });

  it("shows the row's own steps at once, and the rest when the stream is read; a failed read offers Retry", async () => {
    const base = slot("ae-2026-12-17", { open: ["content-request", "content", "test"], steps: steps({ guest: "done", content: "late", test: "due", wrapup: "na" }) });
    const { root, adapter } = await mount({}, 1400, { ...LIST(), slots: [base] });
    // No detail in the fake: the read failed, and the row's facts are there.
    expect(root.querySelector(".ls-det-title")!.textContent).toBe("Lakehouse basics");
    // As many as the row counts ("3 open"), by the names the read stream uses; the steps with nothing open follow.
    expect(root.querySelector(".ls-row .ls-w")!.textContent).toBe("3 open");
    expect(labels(group(root, "Open now")!)).toEqual(["Content request sent", "Content received", "Equipment test"]);
    expect(labels(group(root, "Later")!)).toEqual(["YouTube event", "Host set", "LinkedIn promo"]);
    expect(labels(group(root, "Done")!)).toEqual(["Guest booked"]);
    expect(root.querySelector('.ls-det [role="alert"]')!.textContent).toContain("Could not read this stream: No such stream");
    expect(root.querySelector(".ls-mail")!.textContent).toContain("Could not read the emails.");
    const get = deferred<SlotDetail>();
    vi.mocked(adapter.slot).mockImplementationOnce(() => get.promise);
    buttonOf(root, "Retry").click();
    get.resolve(detail(base));
    await settle();
    expect(root.querySelector('.ls-det [role="alert"]')).toBeNull();
    expect(tickOf(root, "Content received")).toBeDefined();
  });

  it("lists the other task of a step before the stream is read, and does not guess at the blog post", async () => {
    const base = slot("ae-2026-12-17", { open: ["content-request", "promo-steve"], steps: steps({ guest: "done", content: "late", promo: "due" }) });
    const over = slot("ae-2026-12-03", { days: -7, state: "wrapup", open: ["paid-promotion"], steps: steps({ guest: "done", content: "done", test: "done", event: "done", host: "done", promo: "done", wrapup: "late" }) });
    const { root } = await mount({}, 1400, { ...LIST(), slots: [base, over] });
    schedule!.select(base.key);
    await settle();
    expect(labels(group(root, "Open now")!)).toEqual(["Content request sent", "Steve's LinkedIn post"]);
    expect(labels(group(root, "Done")!)).toEqual(["Content received", "Reid's LinkedIn post", "Guest booked"]);
    schedule!.select(over.key);
    await settle();
    expect(labels(group(root, "Open now")!)).toEqual(["Paid promotion"]);
    expect(group(root, "Open now")!.textContent).toContain("Blog post: not read yet");
    expect(group(root, "Not done")).toBeUndefined();
    expect(labels(group(root, "Done")!)).not.toContain("Blog post");
  });

  it("offers no work on a past stream that had no guest but its host, and the ticks to take back", async () => {
    const past = slot("ae-2026-12-03", { days: -7, state: "done", guest: null, open: [], steps: steps({ wrapup: "na" }) });
    const d = detail(past, { host: null });
    d.fields.adRun = { value: true, source: "override", by: "Reid" };
    d.fields.host = { value: null, source: "pipeline" };
    const { root } = await mount({ [past.key]: d }, 1400, { ...LIST(), slots: [past] });
    schedule!.select(past.key);
    await settle();
    expect(all(root, ".ls-sub").map((node) => node.getAttribute("aria-label"))).toEqual(["Not done", "Done"]);
    const controls = (name: string) => all(group(root, name)!, "button").map((node) => node.textContent);
    expect([labels(group(root, "Not done")!), controls("Not done")]).toEqual([["Host"], ["Reid", "Steve", "Joint"]]);
    expect([labels(group(root, "Done")!), controls("Done")]).toEqual([["Paid promotion"], ["Paid promotion"]]);
  });
});

describe("every change", () => {
  const TICKS: Array<[string, Field, Slot["state"]]> = [
    ["Content request sent", "contentRequestSent", "booked"],
    ["Content received", "contentReceived", "booked"],
    ["Equipment test, Dec 15", "equipmentTest", "booked"],
    ["Reid's LinkedIn post", "linkedinReidPosted", "booked"],
    ["Steve's LinkedIn post", "linkedinStevePosted", "booked"],
    ["Paid promotion", "adRun", "wrapup"],
    ["Blog post", "blogPublished", "wrapup"],
  ];

  it.each(TICKS)("posts {key, field, value} for %s and keeps the answer", async (label, field, state) => {
    const base = slot("ae-2026-12-17", { state });
    const { root, set } = await mount({ [base.key]: detail(base) }, 1400, { ...LIST(), slots: [base] });
    tickOf(root, label).click();
    expect(set).toHaveBeenCalledWith(base.key, field, true);
    // Optimistic: ticked before the answer.
    expect(tickOf(root, label).getAttribute("aria-checked")).toBe("true");
    await settle();
    expect(tickOf(root, label).getAttribute("aria-checked")).toBe("true");
    expect(root.textContent).toContain(`Saved: ${label}.`);
    expect(root.textContent).toContain("set by Reid");
  });

  it.each(TICKS)("rolls %s back and says why when the save fails", async (label, _field, state) => {
    const base = slot("ae-2026-12-17", { state });
    const { root, set } = await mount({ [base.key]: detail(base) }, 1400, { ...LIST(), slots: [base] });
    set.mockRejectedValueOnce(new Error("server said no"));
    tickOf(root, label).click();
    expect(tickOf(root, label).getAttribute("aria-checked")).toBe("true");
    await settle();
    expect(tickOf(root, label).getAttribute("aria-checked")).toBe("false");
    expect(root.textContent).toContain(`Could not save "${label}": server said no. Nothing changed; try again.`);
  });

  it("keeps a hand-ticked wrap-up on its dimmed done row, where null takes it back", async () => {
    const base = slot("hc-2026-11-27", { days: -13, state: "done", dim: true });
    const d = detail(base);
    d.fields.blogPublished = { value: true, source: "override", by: "Reid" };
    const { root, set } = await mount({ [base.key]: d }, 1400, { ...LIST(), slots: [base] });
    schedule!.select(base.key);
    await settle();
    expect(tickOf(root, "Blog post").getAttribute("aria-checked")).toBe("true");
    tickOf(root, "Blog post").click();
    expect(set).toHaveBeenCalledWith(base.key, "blogPublished", null);
  });

  it("leaves the read time out when the schedule was never read", async () => {
    await mount({}, 1400, { ...LIST(), read_at: null });
    expect(schedule!.sub.textContent).toBe("HC Fridays, AE Thursdays, every other week");
  });

  it("sends null to take back a hand-set tick, and shows who set it", async () => {
    const base = slot("ae-2026-12-17");
    const d = detail(base);
    d.fields.contentReceived = { value: true, source: "override", by: "Steve", at: "2026-12-09T10:00:00Z" };
    const { root, set } = await mount({ [base.key]: d }, 1400, { ...LIST(), slots: [base] });
    expect(root.textContent).toContain("set by Steve");
    tickOf(root, "Content received").click();
    expect(set).toHaveBeenCalledWith(base.key, "contentReceived", null);
  });

  it("keeps a tick the pipeline found, which cannot be taken back", async () => {
    const base = slot("ae-2026-12-17");
    const d = detail(base);
    d.fields.contentRequestSent = { value: true, source: "pipeline" };
    const { root, set } = await mount({ [base.key]: d }, 1400, { ...LIST(), slots: [base] });
    const box = tickOf(root, "Content request sent");
    expect(box.getAttribute("aria-disabled")).toBe("true");
    box.click();
    expect(set).not.toHaveBeenCalled();
  });

  it("posts the host, and null to go back to the pipeline's host", async () => {
    const base = slot("ae-2026-12-17");
    const d = detail(base);
    const { root, set } = await mount({ [base.key]: d }, 1400, { ...LIST(), slots: [base] });
    all(root, '.ls-seg [role="radio"]').find((b) => b.textContent === "Steve")!.click();
    expect(set).toHaveBeenLastCalledWith(base.key, "host", "steve");
    await settle();
    // Now an override: the reset link sends null.
    buttonOf(root, "Use the pipeline's").click();
    expect(set).toHaveBeenLastCalledWith(base.key, "host", null);
  });

  it("posts skip from Skip, and a tick from its box", async () => {
    const base = slot("ae-2026-12-17");
    const { root, set } = await mount({ [base.key]: detail(base) }, 1400, { ...LIST(), slots: [base] });
    tickOf(root, "Content received").click();
    expect(set).toHaveBeenLastCalledWith(base.key, "contentReceived", true);
    await settle();
    buttonOf(root, "Skip this stream").click();
    expect(set).toHaveBeenLastCalledWith(base.key, "skip", true);
  });

  it("copies a template and a draft through the adapter", async () => {
    const base = slot("ae-2026-12-17");
    const { root, adapter } = await mount({ [base.key]: detail(base) }, 1400, { ...LIST(), slots: [base] });
    buttonOf(root, "Copy email: content request").click();
    expect(adapter.copy).toHaveBeenLastCalledWith("Hi, could you send your content?", undefined);
    buttonOf(root, "Copy draft: Steve's LinkedIn post").click();
    expect(adapter.copy).toHaveBeenLastCalledWith("Steve's draft text", "<p>Steve&#39;s draft text</p>");
  });
});

describe("what a copy puts on the clipboard", () => {
  /** The types the page's copy command sets; a plain copy sets none and takes the selected text. */
  let clip: Record<string, string> = {};
  beforeEach(() => {
    Object.defineProperty(document, "execCommand", {
      configurable: true,
      value: () => {
        clip = {};
        const event = Object.assign(new Event("copy", { bubbles: true, cancelable: true }), { clipboardData: { setData: (type: string, value: string) => void (clip[type] = value) } });
        if (document.dispatchEvent(event)) clip = { "text/plain": document.querySelector<HTMLTextAreaElement>("textarea.clip")!.value };
        return true;
      },
    });
  });
  afterEach(() => void Reflect.deleteProperty(document, "execCommand"));

  const outlook = "https://outlook.office.com/mail/inbox/id/AAMkFake";
  const POST = "First <line>\nsecond line\n\nLast one";
  const HTML = "<p>First &lt;line&gt;</p><p>second line</p><p><br></p><p>Last one</p>";

  it.each([
    ["the Admin Center", () => adminAdapter({} as ExtensionContext).copy],
    ["the streams site", () => streamsAdapter({ fetch: vi.fn(), go: vi.fn() }).copy],
  ])("on %s, a LinkedIn draft keeps its blank lines, and an email and a link stay plain text", async (_, copyOf) => {
    const base = slot("ae-2026-12-17");
    const d = detail(base, {
      drafts: { reid: POST, steve: POST },
      content_request_template: POST,
      email: { summary: "Guest confirmed.", last_reply_at: null, messages: [{ at: "2026-12-09T15:00:00Z", direction: "in", subject: "Re: stream", preview: "Yes", web_link: outlook }], clipped: 0 },
    });
    const { root, adapter } = await mount({ [base.key]: d }, 1400, { ...LIST(), slots: [base] });
    vi.mocked(adapter.copy).mockImplementation(copyOf());
    for (const who of ["Reid", "Steve"]) {
      buttonOf(root, `Copy draft: ${who}'s LinkedIn post`).click();
      expect(clip).toEqual({ "text/plain": POST, "text/html": HTML });
      await settle();
    }
    buttonOf(root, "Copy email: content request").click();
    expect(clip).toEqual({ "text/plain": POST });
    await settle();
    root.querySelector<HTMLButtonElement>(".ls-msg-line")!.click();
    await settle();
    buttonOf(root, "Copy link").click();
    expect(clip).toEqual({ "text/plain": outlook });
  });
});

/** A promise the test settles by hand, to pick the order two answers land in. */
function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (error: unknown) => void;
  const promise = new Promise<T>((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

describe("review round 1 (2026-12-11)", () => {
  it("rewrites a stream's YouTube address to a shape the host opens, or offers no button", () => {
    const ID = "abc123DEF45";
    expect(youtubeHref(`https://www.youtube.com/watch?v=${ID}`)).toBe(`https://www.youtube.com/watch?v=${ID}`);
    expect(youtubeHref(`https://youtube.com/watch?v=${ID}&t=30&si=x`)).toBe(`https://www.youtube.com/watch?v=${ID}`);
    expect(youtubeHref(`https://youtu.be/${ID}?si=x`)).toBe(`https://www.youtube.com/watch?v=${ID}`);
    expect(youtubeHref(`https://www.youtube.com/live/${ID}?feature=share`)).toBe(`https://www.youtube.com/live/${ID}`);
    expect(youtubeHref(`https://studio.youtube.com/video/${ID}/edit`)).toBe(`https://www.youtube.com/watch?v=${ID}`);
    for (const bad of [
      "https://www.youtube.com/watch?v=short",
      `https://www.youtube.com/embed/${ID}`,
      `https://studio.youtube.com/video/${ID}`,
      `https://studio.youtube.com/video/${ID.slice(0, 10)}./edit`,
      `https://studio.youtube.com/video/${ID}/edit/x`,
      `http://studio.youtube.com/video/${ID}/edit`,
      `https://m.youtube.com/watch?v=${ID}`,
      `http://www.youtube.com/watch?v=${ID}`,
      `https://www.youtube.com/watch?v=${ID.slice(0, 10)}.`,
      null,
    ]) {
      expect(youtubeHref(bad)).toBeNull();
    }
  });

  it("opens the canonical YouTube page, and offers an Outlook message as Copy link only", async () => {
    const base = slot("ae-2026-12-17");
    const outlook = "https://outlook.office.com/mail/inbox/id/AAMkFake";
    const d = detail(base, {
      youtube_url: "https://youtu.be/abc123DEF45?si=tracking",
      email: { summary: "Guest confirmed.", last_reply_at: null, messages: [{ at: "2026-12-09T15:00:00Z", direction: "in", subject: "Re: stream", preview: "Yes", web_link: outlook }], clipped: 0 },
    });
    const { root, adapter } = await mount({ [base.key]: d }, 1400, { ...LIST(), slots: [base] });
    const yt = all(root, "a.ls-yt")[0]!;
    expect(yt.getAttribute("href")).toBe("https://www.youtube.com/watch?v=abc123DEF45");
    yt.click();
    expect(adapter.open).toHaveBeenCalledWith("https://www.youtube.com/watch?v=abc123DEF45");
    root.querySelector<HTMLButtonElement>(".ls-msg-line")!.click();
    await settle();
    expect(root.textContent).not.toContain("Open in Outlook");
    expect(all(root, "a").some((a) => a.getAttribute("href")?.includes("outlook"))).toBe(false);
    buttonOf(root, "Copy link").click();
    expect(adapter.copy).toHaveBeenLastCalledWith(outlook, undefined);
    expect(adapter.open).toHaveBeenCalledTimes(1);
  });

  it("keeps the selection in memory across polls and never touches the URL", async () => {
    const replace = vi.spyOn(history, "replaceState");
    const push = vi.spyOn(history, "pushState");
    const before = location.href;
    const wrapup = LIST().slots[2]!;
    const details = Object.fromEntries(LIST().slots.map((s) => [s.key, detail(s)]));
    const { root } = await mount(details);
    schedule!.select(wrapup.key);
    await settle();
    schedule!.setList(LIST(), null);
    await settle();
    schedule!.setList(LIST(), null);
    await settle();
    expect(schedule!.selected()).toBe(wrapup.key);
    expect(root.querySelector(".ls-row.is-sel")?.getAttribute("data-key")).toBe(wrapup.key);
    expect(replace).not.toHaveBeenCalled();
    expect(push).not.toHaveBeenCalled();
    expect(location.href).toBe(before);
    replace.mockRestore();
    push.mockRestore();
  });

  it.each([
    ["the GET lands first", "get"],
    ["the POST lands first", "post"],
  ])("drops a detail read started before a write when %s", async (_name, first) => {
    const base = slot("ae-2026-12-17");
    const old = detail(base);
    const { root, adapter, set } = await mount({ [base.key]: old }, 1400, { ...LIST(), slots: [base] });
    const get = deferred<SlotDetail>();
    const post = deferred<SlotDetail>();
    vi.mocked(adapter.slot).mockImplementationOnce(() => get.promise);
    set.mockImplementationOnce(() => post.promise);
    // A poll starts a read, then a tick goes out before it answers.
    schedule!.setList({ ...LIST(), slots: [base] }, null);
    tickOf(root, "Content received").click();
    expect(tickOf(root, "Content received").getAttribute("aria-checked")).toBe("true");
    const saved = { ...old, fields: { ...old.fields, contentReceived: { value: true, source: "override" as const, by: "Reid" } } };
    if (first === "get") {
      get.resolve(old);
      await settle();
      expect(tickOf(root, "Content received").getAttribute("aria-checked")).toBe("true");
      post.resolve(saved);
    } else {
      post.resolve(saved);
      await settle();
      get.resolve(old);
    }
    await settle();
    expect(tickOf(root, "Content received").getAttribute("aria-checked")).toBe("true");
    expect(root.textContent).toContain("set by Reid");
  });

  it("shows a failed refresh above the cached detail", async () => {
    const base = slot("ae-2026-12-17");
    const { root, adapter } = await mount({ [base.key]: detail(base) }, 1400, { ...LIST(), slots: [base] });
    vi.mocked(adapter.slot).mockRejectedValueOnce(new Error("server is down"));
    schedule!.setList({ ...LIST(), slots: [base] }, null);
    await settle();
    const banner = root.querySelector<HTMLElement>('.ls-det [role="alert"]');
    expect(banner?.textContent).toBe("Could not refresh this stream: server is down. Showing the last read.Retry");
    // Above the cached ticks, which stay.
    const ticks = root.querySelector(".ls-tick")!;
    expect(banner!.compareDocumentPosition(ticks) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  it("clears the list, the cached details and the selection on off, and drops a read still out", async () => {
    const base = slot("ae-2026-12-17");
    const { root, adapter } = await mount({ [base.key]: detail(base, { guest_email: "first@example.test" }) }, 1400, { ...LIST(), slots: [base] });
    const get = deferred<SlotDetail>();
    vi.mocked(adapter.slot).mockImplementationOnce(() => get.promise);
    schedule!.setList({ ...LIST(), slots: [base] }, null);
    schedule!.setList({ off: true }, null);
    await settle();
    expect(all(root, ".ls-row")).toHaveLength(0);
    expect(root.querySelector(".ls-det")).toBeNull();
    expect(schedule!.selected()).toBeNull();
    // The read that was out answers after off: nothing of it is kept.
    get.resolve(detail(base, { guest_email: "stale@example.test" }));
    await settle();
    expect(root.textContent).not.toContain("stale@example.test");
    // Back on: the detail is read again, not taken from before.
    const calls = vi.mocked(adapter.slot).mock.calls.length;
    schedule!.setList({ ...LIST(), slots: [base] }, null);
    await settle();
    expect(vi.mocked(adapter.slot).mock.calls.length).toBeGreaterThan(calls);
    expect(root.querySelector(".ls-det-facts")!.textContent).toContain("first@example.test");
    expect(root.textContent).not.toContain("stale@example.test");
  });

  it("shows Saved or Could not save only on the stream it belongs to", async () => {
    const a = slot("ae-2026-12-17");
    const b = slot("ae-2027-01-14", { guest: "Lee Example" });
    const { root, set } = await mount({ [a.key]: detail(a), [b.key]: detail(b) }, 1400, { ...LIST(), slots: [a, b] });
    const post = deferred<SlotDetail>();
    set.mockImplementationOnce(() => post.promise);
    tickOf(root, "Content received").click();
    schedule!.select(b.key);
    await settle();
    post.reject(new Error("server said no"));
    await settle();
    expect(root.querySelector(".ls-det-facts")?.textContent).toBe("Lee Example");
    expect(root.querySelector(".ls-det-msg")).toBeNull();
    schedule!.select(a.key);
    await settle();
    expect(root.querySelector(".ls-det-msg")?.textContent).toContain('Could not save "Content received"');
  });

  it("never sends true from Bring back this stream", async () => {
    const pipelineSkipped = slot("ae-2026-12-17", { state: "skipped", dim: true });
    const handSkipped = slot("ae-2027-01-14", { state: "skipped", dim: true });
    const takenBack = slot("ae-2027-01-28", { state: "skipped", dim: true });
    const d1 = detail(pipelineSkipped, { state: "skipped" });
    d1.fields.skip = { value: false, source: "pipeline" };
    const d2 = detail(handSkipped, { state: "skipped" });
    d2.fields.skip = { value: true, source: "override", by: "Reid" };
    const d3 = detail(takenBack, { state: "skipped" });
    d3.fields.skip = { value: false, source: "override", by: "Reid" };
    const { root, set } = await mount(
      { [pipelineSkipped.key]: d1, [handSkipped.key]: d2, [takenBack.key]: d3 },
      1400,
      { ...LIST(), slots: [pipelineSkipped, handSkipped, takenBack] },
    );
    // Skipped by the pipeline with the skip tick off: nothing a tick could undo, so no button.
    schedule!.select(pipelineSkipped.key);
    await settle();
    expect(buttonOf(root, "Bring back this stream")).toBeUndefined();
    // A hand-set skip, on or off, is cleared with null.
    for (const key of [handSkipped.key, takenBack.key]) {
      schedule!.select(key);
      await settle();
      buttonOf(root, "Bring back this stream").click();
      expect(set).toHaveBeenLastCalledWith(key, "skip", null);
      await settle();
    }
    expect(set.mock.calls.some((call) => call[2] === true)).toBe(false);
  });

  it.each([
    ["Content received", "contentReceived"],
    ["Content request sent", "contentRequestSent"],
    ["Steve's LinkedIn post", "linkedinStevePosted"],
  ])("keeps the focus on the %s tick as it moves to Done", async (label, field) => {
    const base = slot("ae-2026-12-17");
    const { root } = await mount({ [base.key]: detail(base) }, 1400, { ...LIST(), slots: [base] });
    tickOf(root, label).focus();
    tickOf(root, label).click();
    expect(tickOf(root, label).closest(".ls-sub")!.getAttribute("aria-label")).toBe("Done");
    expect((document.activeElement as HTMLElement | null)?.dataset.fk).toBe(`tick:${field}`);
    await settle();
    expect((document.activeElement as HTMLElement | null)?.dataset.fk).toBe(`tick:${field}`);
  });
});

describe("the API calls", () => {
  function contextFor(reply: { ok: boolean; status: number; body: unknown }) {
    const request = vi.fn(async () => reply);
    return { context: { server: { request } } as unknown as ExtensionContext, request };
  }

  it("reads a 404 (the route is not deployed yet) and {off: true} as off", async () => {
    expect(await fetchLivestreams(contextFor({ ok: false, status: 404, body: { error: { message: "Not found" } } }).context)).toEqual({ off: true });
    expect(await fetchLivestreams(contextFor({ ok: true, status: 200, body: { off: true } }).context)).toEqual({ off: true });
    expect(livestreamsTile({ off: true }, null).notSetUp).toBe(true);
  });

  it("posts one field as JSON to the slot route", async () => {
    const { context, request } = contextFor({ ok: true, status: 200, body: {} });
    await setLivestreamField(context, "ae-2026-12-17", "adRun", null);
    expect(request).toHaveBeenCalledWith(
      expect.objectContaining({ method: "POST", path: "/v1/ae/livestreams/slot", body: { key: "ae-2026-12-17", field: "adRun", value: null } }),
    );
  });
});

describe("the keyboard and the width", () => {
  it("picks a layout by the container's width", () => {
    expect([1920, 1120, 1119, 760, 759, 600, 599, 390].map(modeFor)).toEqual(["wide", "wide", "mid", "mid", "one", "one", "phone", "phone"]);
  });

  it("puts the stream beside the schedule when there is room and shows one screen at a time when not, across a resize walk", async () => {
    const booked = LIST().slots[1]!;
    const { root } = await mount({ [booked.key]: detail(booked) });
    const screens = () => [!!root.querySelector(".ls-list"), !!root.querySelector(".ls-det")];
    for (const width of [1920, 1440, 1120, 1119, 760, 759, 420, 1440]) {
      schedule!.setWidth(width);
      expect(root.dataset.mode, String(width)).toBe(modeFor(width));
      // Nothing was opened by hand: one screen is the schedule.
      expect(screens(), String(width)).toEqual([true, width >= 760]);
    }
  });

  it("keeps an open email on screen through a live resize to one screen and back", async () => {
    const base = slot("ae-2026-12-17");
    const email = { summary: null, last_reply_at: null, clipped: 0, messages: [{ at: "2026-12-09T15:00:00Z", direction: "in" as const, subject: "Dates", preview: "The seventh works.", web_link: null }] };
    const { root } = await mount({ [base.key]: detail(base, { email }) }, 1400, { ...LIST(), slots: [base] });
    root.querySelector<HTMLElement>(".ls-msg-line")!.focus();
    root.querySelector<HTMLElement>(".ls-msg-line")!.click();
    for (const width of [900, 700, 390, 1400]) {
      schedule!.setWidth(width);
      expect(root.querySelector(".ls-msg-line")!.getAttribute("aria-expanded"), String(width)).toBe("true");
      expect(document.activeElement, String(width)).toBe(root.querySelector(".ls-msg-line"));
      expect(root.dataset.screen, String(width)).toBe(width < 760 ? "stream" : "list");
    }
  });

  it("opens a stream as its own screen on a phone, and goes back to the row and the same scroll place", async () => {
    const booked = LIST().slots[1]!;
    const empty = LIST().slots[3]!;
    const { root } = await mount({ [booked.key]: detail(booked), [empty.key]: detail(empty) }, 420);
    expect(schedule!.selected()).toBeNull();
    const row = () => root.querySelector<HTMLButtonElement>(`.ls-row[data-key="${empty.key}"]`)!;
    for (const leave of [
      () => buttonOf(root, "Streams").click(),
      () => root.querySelector(".ls-det")!.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true })),
    ]) {
      document.body.scrollTop = 240;
      row().focus();
      // A row is a button: Enter and Space press it.
      row().click();
      await settle();
      expect(schedule!.selected()).toBe(empty.key);
      expect(root.querySelector(".ls-list")).toBeNull();
      expect(document.activeElement).toBe(root.querySelector(".ls-det-title"));
      document.body.scrollTop = 0;
      leave();
      expect(schedule!.selected()).toBeNull();
      expect(root.querySelector(".ls-det")).toBeNull();
      expect(document.activeElement).toBe(row());
      expect(document.body.scrollTop).toBe(240);
    }
  });

  it("moves between rows with the arrow keys", async () => {
    const booked = LIST().slots[1]!;
    const { root } = await mount({ [booked.key]: detail(booked) });
    const rows = all(root, ".ls-row");
    rows[0]!.focus();
    rows[0]!.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowDown", bubbles: true }));
    expect(document.activeElement).toBe(rows[1]);
  });
});

// Round 2 (2026-12-11): every stream shows, one line per email, and Copy link for Steve in the gear's menu.
describe("round 2: every stream, the email lines and the gear menu", () => {
  const many = (): LivestreamList => {
    const slots: Slot[] = [];
    for (let i = 0; i < 16; i += 1) {
      const day = String(1 + i).padStart(2, "0");
      slots.push(slot(`ae-2027-01-${day}`, { days: 20 + i, guest: `Guest ${i}` }));
    }
    return { ...LIST(), slots };
  };
  const mail = (n: number, clipped = 0): SlotDetail["email"] => ({
    summary: "Guest confirmed the date.",
    last_reply_at: null,
    clipped,
    messages: Array.from({ length: n }, (_, i) => ({
      at: `2026-12-${String(10 - (i % 9)).padStart(2, "0")}T15:00:00Z`,
      direction: i % 2 ? ("in" as const) : ("out" as const),
      subject: `Subject ${i}`,
      preview: `Preview ${i}\nsecond line`,
      web_link: null,
    })),
  });

  for (const width of [1400, 800, 420]) {
    it(`draws every stream with no "plus N more" button at ${width} px`, async () => {
      const list = many();
      const first = list.slots[0]!;
      const { root } = await mount({ [first.key]: detail(first) }, width, list);
      expect(all(root, ".ls-row")).toHaveLength(16);
      expect(root.querySelector(".ls-more")).toBeNull();
      expect(root.textContent).not.toContain("more, to");
    });
  }

  it("keeps the written summary behind a closed button beside the emails", async () => {
    const base = slot("ae-2026-12-17");
    const { root } = await mount({ [base.key]: detail(base, { email: mail(3) }) }, 1400, { ...LIST(), slots: [base] });
    const toggle = () => root.querySelector<HTMLButtonElement>(".ls-sumtoggle")!;
    expect(root.querySelector(".ls-mail .ls-lab")!.textContent).toBe("Emails, 3");
    expect(toggle().getAttribute("aria-expanded")).toBe("false");
    expect(document.getElementById(toggle().getAttribute("aria-controls")!)!.hidden).toBe(true);
    toggle().click();
    expect(toggle().getAttribute("aria-expanded")).toBe("true");
    expect(root.querySelector<HTMLElement>(".ls-mail-sum")!.hidden).toBe(false);
    expect(root.querySelector(".ls-mail-sum")!.textContent).toBe("Guest confirmed the date.");
  });

  it("draws each email as its day and its text, never who wrote it, and opens one at a time in place", async () => {
    const base = slot("ae-2026-12-17");
    const { root } = await mount({ [base.key]: detail(base, { email: mail(3) }) }, 1400, { ...LIST(), slots: [base] });
    const lines = () => all(root, ".ls-msg-line") as HTMLButtonElement[];
    expect(lines()).toHaveLength(3);
    expect(root.querySelector(".ls-msgs")!.textContent).not.toMatch(/(from|to) guest/i);
    expect(lines()[0]!.querySelector(".ls-msg-when")?.textContent).toBe("Thu, Dec 10");
    expect(lines()[0]!.querySelector(".ls-msg-prev")?.textContent).toBe("Preview 0\nsecond line");
    expect(lines()[0]!.title).toBe("Subject 0");
    expect(lines().every((line) => line.getAttribute("aria-expanded") === "false")).toBe(true);
    // Every line names an element that exists: its full text, hidden until the line opens.
    for (const line of lines()) expect(document.getElementById(line.getAttribute("aria-controls")!)?.hidden).toBe(true);
    lines()[1]!.focus();
    lines()[1]!.click();
    await settle();
    expect(lines()[1]!.getAttribute("aria-expanded")).toBe("true");
    const full = document.getElementById(lines()[1]!.getAttribute("aria-controls")!)!;
    expect(full.hidden).toBe(false);
    // Open, the line gives the subject and the text is under it, once.
    expect(lines()[1]!.querySelector(".ls-msg-subj")?.textContent).toBe("Subject 1");
    expect(lines()[1]!.querySelector(".ls-msg-prev")).toBeNull();
    expect(full.querySelector(".ls-msg-text")?.textContent).toBe("Preview 1\nsecond line");
    // The focus stays on the line across the redraw.
    expect(document.activeElement).toBe(lines()[1]);
    lines()[2]!.click();
    await settle();
    expect(lines().map((line) => line.getAttribute("aria-expanded"))).toEqual(["false", "false", "true"]);
    lines()[2]!.click();
    await settle();
    expect(lines().every((line) => line.getAttribute("aria-expanded") === "false")).toBe(true);
  });

  it("shows seven emails (four on a phone), then Show N older, and keeps the server's clipped count", async () => {
    const base = slot("ae-2026-12-17");
    const { root } = await mount({ [base.key]: detail(base, { email: mail(10, 2) }) }, 1400, { ...LIST(), slots: [base] });
    expect(all(root, ".ls-msg-line")).toHaveLength(7);
    expect(root.querySelector(".ls-mail .ls-lab")?.textContent).toBe("Emails, 12");
    expect(root.textContent).toContain("2 older emails not shown.");
    buttonOf(root, "Show 3 older").click();
    await settle();
    expect(all(root, ".ls-msg-line")).toHaveLength(10);
    expect(buttonOf(root, "Show 3 older")).toBeUndefined();
    schedule!.stop();
    document.body.replaceChildren();
    const phone = await mount({ [base.key]: detail(base, { email: mail(9) }) }, 420, { ...LIST(), slots: [base] });
    schedule!.select(base.key);
    expect(all(phone.root, ".ls-msg-line")).toHaveLength(4);
    expect(buttonOf(phone.root, "Show 5 older")).toBeDefined();
  });

  it("closes the open line and the older lines when another stream is selected", async () => {
    const a = slot("ae-2026-12-17");
    const b = slot("ae-2027-01-14");
    const details = { [a.key]: detail(a, { email: mail(9) }), [b.key]: detail(b, { email: mail(9) }) };
    const { root } = await mount(details, 1400, { ...LIST(), slots: [a, b] });
    (all(root, ".ls-msg-line")[0] as HTMLButtonElement).click();
    buttonOf(root, "Show 2 older").click();
    await settle();
    expect(all(root, ".ls-msg-line")).toHaveLength(9);
    root.querySelector<HTMLButtonElement>(`.ls-row[data-key="${b.key}"]`)!.click();
    await settle();
    expect(all(root, ".ls-msg-line")).toHaveLength(7);
    expect(all(root, ".ls-msg-line").every((line) => line.getAttribute("aria-expanded") === "false")).toBe(true);
  });

  it("leaves the header with the cadence line only", () => {
    const extras = livestreamsExtras();
    expect(extras.map((node) => node.className)).toEqual(["ls-head-sub"]);
  });

  const cardRoot = (): HTMLElement => {
    const gear = document.createElement("button");
    gear.className = "admin-gear";
    const top = document.createElement("header");
    top.className = "admin-card-top";
    top.append(gear);
    const card = document.createElement("section");
    card.append(top);
    document.body.append(card);
    return card;
  };

  it("puts a menu button in the gear's place with Copy link for Steve and Schedule settings", async () => {
    const card = cardRoot();
    const view = { siteUrl: () => "https://streams.example.com/", copySite: vi.fn(async () => true) };
    const menu = installGearMenu(card, view)!;
    const gear = card.querySelector<HTMLButtonElement>(".admin-gear")!;
    expect(gear).toBe(menu.button);
    expect(gear.getAttribute("aria-haspopup")).toBe("menu");
    expect(gear.getAttribute("aria-expanded")).toBe("false");
    gear.click();
    const list = card.querySelector<HTMLElement>('[role="menu"]')!;
    expect(gear.getAttribute("aria-expanded")).toBe("true");
    expect(gear.getAttribute("aria-controls")).toBe(list.id);
    const items = all(list, '[role="menuitem"]');
    expect(items.map((item) => item.querySelector(".ls-menu-l")?.textContent)).toEqual(["Copy link for Steve", "Schedule settings"]);
    expect(items[0]!.querySelector(".ls-menu-s")?.textContent).toBe("streams.example.com, signed in");
    expect(document.activeElement).toBe(items[0]);
    // The arrows move and wrap; Escape closes and gives the focus back to the gear.
    list.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowDown", bubbles: true }));
    expect(document.activeElement).toBe(items[1]);
    list.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowDown", bubbles: true }));
    expect(document.activeElement).toBe(items[0]);
    list.dispatchEvent(new KeyboardEvent("keydown", { key: "End", bubbles: true }));
    expect(document.activeElement).toBe(items[1]);
    list.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
    expect(list.hidden).toBe(true);
    expect(gear.getAttribute("aria-expanded")).toBe("false");
    expect(document.activeElement).toBe(gear);
    // ArrowUp on the gear opens the menu on its last item.
    gear.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowUp", bubbles: true }));
    expect(document.activeElement).toBe(all(list, '[role="menuitem"]')[1]);
    menu.close();
    // Copy link copies through the schedule and closes the menu.
    gear.click();
    (all(list, '[role="menuitem"]')[0] as HTMLButtonElement).click();
    expect(view.copySite).toHaveBeenCalledTimes(1);
    expect(list.hidden).toBe(true);
    // Schedule settings raises the event every gear raises, for this card.
    const heard = vi.fn();
    card.addEventListener(CARD_SETTINGS_EVENT, (event) => heard((event as CustomEvent).detail));
    gear.click();
    (all(list, '[role="menuitem"]')[1] as HTMLButtonElement).click();
    expect(heard).toHaveBeenCalledWith("livestreams");
    // A click outside closes it.
    gear.click();
    document.body.dispatchEvent(new Event("pointerdown", { bubbles: true }));
    expect(list.hidden).toBe(true);
  });

  it("offers Schedule settings alone when the answer has no site address, and replaces its own menu again", () => {
    const card = cardRoot();
    installGearMenu(card, { siteUrl: () => null, copySite: async () => false });
    const again = installGearMenu(card, { siteUrl: () => null, copySite: async () => false })!;
    expect(card.querySelectorAll(".admin-gear")).toHaveLength(1);
    again.button.click();
    expect(all(card, '[role="menuitem"]').map((item) => item.textContent)).toEqual(["Schedule settings"]);
    expect(siteSubline("not a url")).toBe("");
  });
});

// Review round 1 on round 2 (2026-12-11): the summary follows the answer's own error and every list the card
// takes, the open email line is kept by message, and Tab leaves the gear menu through the gear.
describe("round 2 review fixes", () => {
  const mailOf = (subjects: string[]): SlotDetail["email"] => ({
    summary: null,
    last_reply_at: null,
    clipped: 0,
    // Each message keeps its own time and direction wherever it sits in the list.
    messages: subjects.map((subject) => ({
      at: `2026-12-${String(3 + subject.length).padStart(2, "0")}T15:00:00Z`,
      direction: subject.startsWith("Re:") ? ("in" as const) : ("out" as const),
      subject,
      preview: `About ${subject}`,
      web_link: null,
    })),
  });

  const cardOf = (): HTMLElement => {
    const top = document.createElement("header");
    top.className = "admin-card-top";
    const gear = document.createElement("button");
    gear.className = "admin-gear";
    top.append(gear, ...livestreamsExtras());
    const card = document.createElement("section");
    card.append(top, livestreamsSection());
    document.body.append(card);
    return card;
  };
  const streamChip = () => summaryChips(getSummary()).find((chip) => chip.id === "stream")!;

  afterEach(() => {
    deactivateLivestreams();
    resetSummary();
  });

  it("shows a dash in Next stream when the schedule answers with cached slots and an error", async () => {
    const card = cardOf();
    const base = LIST().slots[1]!;
    const fake = fakeAdapter({ [base.key]: detail(base) }, { ...LIST(), stale: true, error: "The schedule gist could not be read" });
    activateLivestreams({} as ExtensionContext, card, fake.adapter);
    await settle();
    expect(streamChip()).toMatchObject({ value: DASH, title: "Could not be read" });
  });

  it("moves Next stream on at once when the next stream is skipped, with no new poll", async () => {
    const card = cardOf();
    const base = LIST().slots[1]!;
    const details = { [base.key]: detail(base) };
    const fake = fakeAdapter(details);
    fake.set.mockImplementationOnce(async (key, field, value) => {
      const before = details[key]!;
      const next = { ...before, state: "skipped" as const, dim: true, next: "Skipped", fields: { ...before.fields, [field]: { value, source: "override" as const, by: "Reid" } } };
      details[key] = next;
      return next;
    });
    activateLivestreams({} as ExtensionContext, card, fake.adapter);
    await settle();
    expect(streamChip()).toMatchObject({ value: "Thu Dec 17", note: "Pat Example" });
    buttonOf(card, "Skip this stream").click();
    await settle();
    expect(fake.set).toHaveBeenCalledWith(base.key, "skip", true);
    expect(fake.adapter.list).toHaveBeenCalledTimes(1);
    expect(streamChip()).toMatchObject({ value: "Fri Dec 25", note: "No guest" });
  });

  it("keeps the open email line, and its focus, on the same message when a new one arrives at the top", async () => {
    const base = slot("ae-2026-12-17");
    const details = { [base.key]: detail(base, { email: mailOf(["Dates", "Topic", "Gear"]) }) };
    const { root } = await mount(details, 1400, { ...LIST(), slots: [base] });
    const lineOf = (subject: string) => all(root, ".ls-msg-line").find((line) => line.title === subject) as HTMLButtonElement;
    lineOf("Topic").focus();
    lineOf("Topic").click();
    await settle();
    expect(lineOf("Topic").getAttribute("aria-expanded")).toBe("true");
    // A poll reads the stream again, and the guest's new reply is now first.
    details[base.key] = detail(base, { email: mailOf(["Re: Topic", "Dates", "Topic", "Gear"]) });
    schedule!.setList({ ...LIST(), slots: [base] }, null);
    await settle();
    const expanded = all(root, ".ls-msg-line").map((line) => [line.title, line.getAttribute("aria-expanded")]);
    expect(expanded).toEqual([["Re: Topic", "false"], ["Dates", "false"], ["Topic", "true"], ["Gear", "false"]]);
    expect(document.getElementById(lineOf("Topic").getAttribute("aria-controls")!)?.hidden).toBe(false);
    expect(document.activeElement).toBe(lineOf("Topic"));
  });

  it("moves the focus to the gear before Tab hides the menu, and lets Tab carry on from there", () => {
    const card = cardOf();
    const menu = installGearMenu(card, { siteUrl: () => "https://streams.example.com/", copySite: vi.fn(async () => true) })!;
    const gear = menu.button;
    gear.click();
    const list = card.querySelector<HTMLElement>('[role="menu"]')!;
    expect(document.activeElement).toBe(all(list, '[role="menuitem"]')[0]);
    const hiddenWhenFocused: boolean[] = [];
    gear.addEventListener("focus", () => hiddenWhenFocused.push(list.hidden === true));
    const tab = new KeyboardEvent("keydown", { key: "Tab", bubbles: true, cancelable: true });
    list.dispatchEvent(tab);
    expect(hiddenWhenFocused).toEqual([false]);
    expect(document.activeElement).toBe(gear);
    expect(list.hidden).toBe(true);
    expect(gear.getAttribute("aria-expanded")).toBe("false");
    expect(tab.defaultPrevented).toBe(false);
  });
});

describe("what is held of each stream (fix round 1, 2026-12-21)", () => {
  const A = "ae-2026-12-17";
  const B = "ae-2027-01-14";
  const checked = (root: ParentNode, label: string) => tickOf(root, label).getAttribute("aria-checked");
  const received = (d: SlotDetail): SlotDetail => ({ ...d, fields: { ...d.fields, contentReceived: { value: true, source: "override", by: "pat.example@company.example" } } });

  it.each([
    ["the read's old answer first", true],
    ["the save's answer first", false],
  ])("Retry pressed while a save is on its way never unticks it: %s", async (_name, readFirst) => {
    const base = slot(A);
    const old = detail(base);
    const { root, adapter, set } = await mount({ [A]: old }, 1400, { ...LIST(), slots: [base] });
    vi.mocked(adapter.slot).mockRejectedValueOnce(new Error("server is down"));
    schedule!.setList({ ...LIST(), slots: [base] }, null);
    await settle();
    const [get, post] = [deferred<SlotDetail>(), deferred<SlotDetail>()];
    set.mockImplementationOnce(() => post.promise);
    vi.mocked(adapter.slot).mockImplementationOnce(() => get.promise);
    tickOf(root, "Content received").click();
    buttonOf(root, "Retry").click();
    const answers = [() => get.resolve(old), () => post.resolve(received(old))];
    for (const answer of readFirst ? answers : answers.reverse()) {
      answer();
      await settle();
      expect(checked(root, "Content received")).toBe("true");
    }
    expect(root.querySelector(".ls-det-msg")!.textContent).toBe("Saved: Content received.");
    expect(buttonOf(root, "Retry")).toBeUndefined();
  });

  it("makes the read asked for during a save once that save has failed", async () => {
    const base = slot(A);
    const old = detail(base);
    const { root, adapter, set } = await mount({ [A]: old }, 1400, { ...LIST(), slots: [base] });
    const post = deferred<SlotDetail>();
    set.mockImplementationOnce(() => post.promise);
    tickOf(root, "Content received").click();
    const before = vi.mocked(adapter.slot).mock.calls.length;
    schedule!.setList({ ...LIST(), slots: [base] }, null);
    await settle();
    expect(vi.mocked(adapter.slot).mock.calls.length).toBe(before);
    post.reject(new Error("disk full"));
    await settle();
    expect(vi.mocked(adapter.slot).mock.calls.length).toBe(before + 1);
    expect([checked(root, "Content received"), root.querySelector(".ls-det-msg")!.textContent]).toEqual(["false", expect.stringContaining("disk full")]);
  });

  const guestsMail = { summary: null, last_reply_at: null, clipped: 0, messages: [{ at: "2026-12-09T15:00:00Z", direction: "in" as const, subject: "Slides", preview: "Pat's own words", web_link: null }] };

  it("reads a stream again when it is next opened after its row changed, and shows nothing of the guest before", async () => {
    const [a, b] = [slot(A), slot(B, { guest: "Lee Example", title: "Kettles" })];
    const details = { [A]: detail(a, { guest_email: "pat@example.test", email: guestsMail }), [B]: detail(b) };
    const { root, adapter } = await mount(details, 1400, { ...LIST(), slots: [a, b] });
    schedule!.select(B);
    await settle();
    const reads = () => vi.mocked(adapter.slot).mock.calls.filter(([key]) => key === A).length;
    const before = reads();
    // The same rows again: what is held stands.
    schedule!.setList({ ...LIST(), slots: [slot(A), b] }, null);
    schedule!.select(A);
    await settle();
    expect(reads()).toBe(before);
    schedule!.select(B);
    const next = slot(A, { guest: "Robin Sample", title: "Teapots" });
    schedule!.setList({ ...LIST(), slots: [next, b] }, null);
    await settle();
    expect(reads()).toBe(before);
    const get = deferred<SlotDetail>();
    vi.mocked(adapter.slot).mockImplementationOnce(() => get.promise);
    schedule!.select(A);
    expect(reads()).toBe(before + 1);
    expect(root.querySelector(".ls-det-title")!.textContent).toBe("Teapots");
    expect(root.querySelector(".ls-det-facts")!.textContent).toBe("Robin Sample");
    expect(root.querySelector(".ls-det")!.textContent).not.toMatch(/Pat|pat@/);
    get.resolve(detail(next, { guest_email: "robin@example.test" }));
    await settle();
    expect(root.querySelector(".ls-det-facts")!.textContent).toContain("robin@example.test");
  });

  it("shows the open stream's new title and steps at once, over the tasks it holds", async () => {
    const a = slot(A);
    const { root, adapter } = await mount({ [A]: detail(a) }, 1400, { ...LIST(), slots: [a] });
    const get = deferred<SlotDetail>();
    vi.mocked(adapter.slot).mockImplementationOnce(() => get.promise);
    schedule!.setList({ ...LIST(), slots: [slot(A, { title: "Teapots", open: ["content"], steps: steps({ guest: "done", content: "late" }) })] }, null);
    expect(root.querySelector(".ls-det-title")!.textContent).toBe("Teapots");
    expect(all(root, ".ls-sub.is-open .ls-lbl").map((n) => n.textContent)).toEqual(["Content received"]);
  });

  it("does not let a read from before the row changed bring the old guest back", async () => {
    const a = slot(A);
    const { root, adapter } = await mount({ [A]: detail(a) }, 1400, { ...LIST(), slots: [a] });
    const get = deferred<SlotDetail>();
    const next = slot(A, { guest: "Robin Sample" });
    vi.mocked(adapter.slot).mockImplementationOnce(() => get.promise).mockResolvedValueOnce(detail(next));
    schedule!.setList({ ...LIST(), slots: [slot(A)] }, null);
    schedule!.setList({ ...LIST(), slots: [next] }, null);
    get.resolve(detail(a));
    await settle();
    expect(root.querySelector(".ls-row .ls-g")!.textContent).toBe("Robin Sample");
    expect(root.querySelector(".ls-det-facts")!.textContent).toBe("Robin Sample");
  });

  it("does not let a save from before the row changed bring the old guest back, and reads the stream once it lands", async () => {
    const a = slot(A);
    const next = slot(A, { guest: "Robin Sample", title: "Teapots" });
    const old = detail(a, { guest_email: "pat@example.test", email: guestsMail });
    const { root, adapter, set } = await mount({ [A]: old }, 1400, { ...LIST(), slots: [a] });
    const [post, get] = [deferred<SlotDetail>(), deferred<SlotDetail>()];
    set.mockImplementationOnce(() => post.promise);
    vi.mocked(adapter.slot).mockImplementationOnce(() => get.promise);
    tickOf(root, "Content received").click();
    const before = vi.mocked(adapter.slot).mock.calls.length;
    schedule!.setList({ ...LIST(), slots: [next] }, null);
    post.resolve(received(old));
    await settle();
    expect(root.textContent).not.toMatch(/Pat|pat@/);
    expect(root.querySelector(".ls-row .ls-g")!.textContent).toBe("Robin Sample");
    expect(root.querySelector(".ls-det-msg")!.textContent).toBe("Saved: Content received.");
    expect(vi.mocked(adapter.slot).mock.calls.length).toBe(before + 1);
    get.resolve(received(detail(next, { guest_email: "robin@example.test" })));
    await settle();
    expect(root.querySelector(".ls-det-facts")!.textContent).toBe("Robin Sample, robin@example.test");
    expect(checked(root, "Content received")).toBe("true");
  });

  it.each(["read", "save"])("takes an off answer to a %s as the card being off, and tells the page", async (what) => {
    const a = slot(A);
    const fake = fakeAdapter({ [A]: detail(a) }, { ...LIST(), slots: [a] });
    const onList = vi.fn();
    schedule = createSchedule({ adapter: fake.adapter, onList });
    document.body.append(schedule.root);
    schedule.setList({ ...LIST(), slots: [a] }, null);
    await settle();
    if (what === "read") vi.mocked(fake.adapter.slot).mockResolvedValueOnce({ off: true });
    else vi.mocked(fake.adapter.set).mockResolvedValueOnce({ off: true });
    if (what === "read") schedule.setList({ ...LIST(), slots: [a] }, null);
    else buttonOf(schedule.root, "Skip this stream").click();
    await settle();
    expect(onList).toHaveBeenLastCalledWith({ off: true });
    expect([all(schedule.root, ".ls-row, .ls-det").length, schedule.selected()]).toEqual([0, null]);
    expect(schedule.root.textContent).toBe("StreamsThe schedule is not set up on the box yet.");
  });
});

describe("the streams screen keeps its place (fix round 1, 2026-12-21)", () => {
  const messages = (n: number) =>
    Array.from({ length: n }, (_, i) => ({ at: `2026-12-${String(20 - i).padStart(2, "0")}T15:00:00Z`, direction: "out" as "in" | "out", subject: `Subject ${i}`, preview: `Preview ${i}`, web_link: null }));
  const email = (n: number): SlotDetail["email"] => ({ summary: null, last_reply_at: null, clipped: 0, messages: messages(n) });

  it("shows the open email however far down new ones push it", async () => {
    const base = slot("ae-2026-12-17");
    const { root } = await mount({ [base.key]: detail(base, { email: email(9) }) }, 1400, { ...LIST(), slots: [base] });
    all(root, ".ls-msg-line")[6]!.click();
    schedule!.setWidth(420); // a phone shows four
    expect(all(root, ".ls-msg-line")).toHaveLength(7);
    expect(all(root, ".ls-msg-line")[6]!.getAttribute("aria-expanded")).toBe("true");
    expect(buttonOf(root, "Show 2 older")).toBeDefined();
  });

  it("says when the guest last wrote while the email that would show it is still hidden", async () => {
    const base = slot("ae-2026-12-17");
    const mail = email(9)!;
    mail.messages[8]!.direction = "in";
    mail.last_reply_at = mail.messages[8]!.at;
    const { root } = await mount({ [base.key]: detail(base, { email: mail }) }, 1400, { ...LIST(), slots: [base] });
    const said = () => root.querySelector(".ls-mail")!.textContent!.toLowerCase().includes("last repl");
    expect(said()).toBe(true);
    buttonOf(root, "Show 2 older").click();
    expect(said()).toBe(false);
  });

  it("does not open a stream over the schedule when the toast's Undo changes one", async () => {
    const [a, b] = [slot("ae-2026-12-17"), slot("ae-2026-12-31")];
    const list = { ...LIST(), slots: [a, b] };
    const results: SkipResult[] = [];
    schedule = createSchedule({ adapter: fakeAdapter({ [a.key]: detail(a), [b.key]: detail(b) }, list).adapter, onSkip: (result) => results.push(result) });
    const { root } = schedule;
    document.body.append(root);
    schedule.setWidth(420);
    schedule.setList(list, null);
    schedule.select(a.key);
    await settle();
    buttonOf(root, "Skip this stream").click();
    await settle();
    root.querySelector<HTMLElement>(".ls-back")!.click();
    expect(root.dataset.screen).toBe("list");
    results[0]!.undo!();
    await settle();
    expect(root.dataset.screen).toBe("list");
  });

  it("opens the fold when the open stream moves under it by a poll, once", async () => {
    const [a, b] = [slot("ae-2026-12-17"), slot("ae-2026-12-31")];
    const list = { ...LIST(), slots: [a, b] };
    const { root } = await mount({ [a.key]: detail(a), [b.key]: detail(b) }, 1400, list);
    const fold = () => root.querySelector(".ls-fold")!.getAttribute("aria-expanded");
    const passed = { ...list, slots: [slot(a.key, { days: -1, state: "done" }), b] };
    schedule!.setList(passed, null);
    expect(fold()).toBe("true");
    root.querySelector<HTMLElement>(".ls-fold")!.click();
    schedule!.setList(passed, null);
    expect(fold()).toBe("false");
  });

  it("draws no fold button when every stream is past, and shows their rows", async () => {
    const a = slot("ae-2026-12-03", { days: -7, state: "done" });
    const { root } = await mount({ [a.key]: detail(a) }, 1400, { ...LIST(), slots: [a] });
    expect(root.querySelector(".ls-fold")).toBeNull();
    const row = root.querySelector<HTMLElement>(".ls-row")!;
    expect(row.closest("[hidden]")).toBeNull();
  });

  it("goes back to the very top of a schedule that was not scrolled", async () => {
    const a = slot("ae-2026-12-17");
    const { root } = await mount({ [a.key]: detail(a) }, 420, { ...LIST(), slots: [a] });
    const box = root.parentElement!;
    box.scrollTop = 0;
    root.querySelector<HTMLElement>(".ls-row")!.click();
    await settle();
    box.scrollTop = 300;
    root.querySelector<HTMLElement>(".ls-back")!.click();
    expect(box.scrollTop).toBe(0);
  });

  it("tells the page each time another stream is on screen, also one already read", async () => {
    const [a, b] = [slot("ae-2026-12-17"), slot("ae-2026-12-31")];
    const list = { ...LIST(), slots: [a, b] };
    const told: Array<string | null> = [];
    schedule = createSchedule({ adapter: fakeAdapter({ [a.key]: detail(a), [b.key]: detail(b) }, list).adapter, onSelect: (key) => told.push(key) });
    document.body.append(schedule.root);
    schedule.setWidth(1400);
    schedule.setList(list, null);
    await settle();
    for (const at of [1, 0, 1]) {
      all(schedule.root, ".ls-row")[at]!.click();
      await settle();
    }
    expect(told).toEqual([a.key, b.key, a.key, b.key]);
  });

  it("keeps what is selected in the copy box through a poll", async () => {
    const base = slot("ae-2026-12-17", { open: ["content-request"] });
    const list = { ...LIST(), slots: [base] };
    const { root, adapter } = await mount({ [base.key]: detail(base) }, 1400, list);
    vi.mocked(adapter.copy).mockResolvedValueOnce(false);
    all(root, 'button[data-fk="copy:content"]')[0]!.click();
    await settle();
    const box = root.querySelector<HTMLTextAreaElement>(".ls-copytext")!;
    box.focus();
    box.setSelectionRange(4, 9);
    schedule!.setList({ ...list, read_at: "2026-12-10T18:00:00Z" }, null);
    await settle();
    expect(root.querySelector(".ls-copytext")).toBe(box);
    expect(document.activeElement).toBe(box);
    expect([box.selectionStart, box.selectionEnd]).toEqual([4, 9]);
  });

  it("keeps the focus on Skip and Bring back while they save, and on the heading when the button is gone", async () => {
    const base = slot("ae-2026-12-17");
    const list = { ...LIST(), slots: [base] };
    const { root, adapter, set } = await mount({ [base.key]: detail(base) }, 1400, list);
    const answer = deferred<SlotDetail>();
    set.mockImplementationOnce(() => answer.promise);
    const skip = buttonOf(root, "Skip this stream");
    skip.focus();
    skip.click();
    expect((document.activeElement as HTMLElement).dataset.fk).toBe("skip");
    expect(document.activeElement!.getAttribute("aria-disabled")).toBe("true");
    (document.activeElement as HTMLElement).click();
    expect(set).toHaveBeenCalledTimes(1);
    // The pipeline skipped it as well: there is no way back, so no button to stand on.
    const skipped = detail(base, { state: "skipped", dim: true });
    answer.resolve(skipped);
    await settle();
    expect(adapter.set).toHaveBeenCalledTimes(1);
    expect(root.querySelector('[data-fk="skip"]')).toBeNull();
    expect(document.activeElement).toBe(root.querySelector(".ls-det-title"));
  });
});

describe("the names real data gives (2026-12-21)", () => {
  const PIN = "\u{1F4CC}";

  it.each([
    [`${PIN} AE`, ""],
    [`Canceled: ${PIN} AE:`, ""],
    [`Cancelled: ${PIN} HC: Robin Sample`, "Robin Sample"],
    ["Robin S: HC", "Robin S"],
    ["AE - Robin Sample", "Robin Sample"],
    ["Robin Sample \u2013 AE", "Robin Sample"],
    ["Robin Sample (He / Him)", "Robin Sample"],
    [`${PIN}\uFE0F Robin Sample (She/Her): HC`, "Robin Sample"],
    ["Aeryn HCole", "Aeryn HCole"],
    ["Robin Sample-Case", "Robin Sample-Case"],
    ["AEsop Example", "AEsop Example"],
    ["Robin (Rob) Sample", "Robin (Rob) Sample"],
  ])("shows %j as %j", (raw, shown) => expect(guestName(raw)).toBe(shown));

  it("shows the same name in the row and the stream's head, and the schedule's own words on hover", async () => {
    const named = slot("ae-2026-12-17", { guest: "Robin Sample (He / Him)", title: null });
    const bare = slot("ae-2026-12-31", { guest: `Canceled: ${PIN} AE:`, title: null });
    const { root } = await mount({ [named.key]: detail(named), [bare.key]: detail(bare) }, 1400, { ...LIST(), slots: [named, bare] });
    const cells = all(root, ".ls-g").map((node) => [node.textContent, node.title]);
    expect(cells).toEqual([["Robin Sample", "Robin Sample (He / Him)"], ["Guest not named", `Canceled: ${PIN} AE:`]]);
    const head = () => root.querySelector<HTMLElement>(".ls-det-title")!;
    expect([head().textContent, head().title.startsWith("Robin Sample (He / Him)")]).toEqual(["Robin Sample", true]);
    schedule!.select(bare.key);
    await settle();
    expect([head().textContent, head().title.startsWith(`Canceled: ${PIN} AE:`)]).toEqual(["Guest not named", true]);
  });

  it("shows who set a tick by the part before the @, with the whole address on hover", async () => {
    const by = "robin.long-sample@company.example.com";
    expect([setByText({ value: true, source: "override", by }), setByText({ value: true, source: "override", by }, true)]).toEqual(["set by robin.long-sample", `set by ${by}`]);
    const base = slot("ae-2026-12-17");
    const d = detail(base);
    d.fields.contentReceived = { value: true, source: "override", by };
    d.fields.host = { value: "steve", source: "override", by };
    d.fields.skip = { value: false, source: "override", by };
    const { root } = await mount({ [base.key]: d }, 1400, { ...LIST(), slots: [base] });
    expect(root.textContent).toContain("set by robin.long-sample");
    expect(root.textContent).not.toContain("company.example.com");
    for (const sel of [".ls-note", ".ls-host .ls-tsub", ".ls-det-facts"]) expect(all(root, sel).some((node) => node.title.includes(by)), sel).toBe(true);
  });
});

describe("the streams screen's styles (2026-12-21)", () => {
  const hex = (rule: string, name: string) => new RegExp(`${name}: (#[0-9a-f]{6})`).exec(css.slice(css.indexOf(rule)))![1]!;
  const light = (color: string) => {
    const [r, g, b] = [1, 3, 5].map((at) => parseInt(color.slice(at, at + 2), 16) / 255).map((v) => (v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4)) as [number, number, number];
    return 0.2126 * r + 0.7152 * g + 0.0722 * b;
  };
  const contrast = (a: string, b: string) => (Math.max(light(a), light(b)) + 0.05) / (Math.min(light(a), light(b)) + 0.05);

  it("draws the unticked box and the quiet squares at 3 to 1 or more, on every surface they stand on", () => {
    const ramps = { light: ["\n.ls {", "\n.fabric.admin,\n.nt-sheet {"], dark: ['\n:root[data-theme="dark"] .ls {', '\n:root[data-theme="dark"] .fabric.admin,'], page: ["\n.st-page .ls {", "\n.st-page .ls {"] };
    for (const [theme, [mark, surface]] of Object.entries(ramps)) {
      for (const name of ["--s1", "--s2", "--s3"]) expect(contrast(hex(mark!, "--lq"), hex(surface!, name)), `${theme} ${name}`).toBeGreaterThanOrEqual(3);
    }
    for (const rule of [".ls-box {", ".ls-st {", ".ls .ls-st.is-na {"]) expect(css.slice(css.indexOf(`\n${rule}`)).split("}")[0]).toContain("var(--lq)");
  });

  it("leaves the squares out in every phone row, and no width between two row layouts", () => {
    expect(css).toContain('.ls[data-mode="phone"] .ls-steps { display: none; }');
    expect(css).toContain("@container lslist (width < 430px)");
    expect(css).toContain("@container lslist (430px <= width");
  });
});
