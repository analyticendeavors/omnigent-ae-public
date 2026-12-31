// The Box health band's tiles (2026-12-23, boxTiles.ts): values, day lines, words beside every tone, and the
// answers that lack a field.
import { describe, expect, it } from "vitest";
import type { BoxActionOffer, BoxHealthView } from "../src/api";
import { fillTiles, runnableOffers, tilesNode, tileViews } from "../src/boxTiles";

const GB = 1024 ** 3;

const offer = (extra: Partial<BoxActionOffer> = {}): BoxActionOffer => ({
  id: "docker_prune",
  owner: "all",
  label: "Prune Docker",
  count: 3,
  files: 0,
  bytes: 8 * GB,
  confirm: "Prune?",
  can_run: true,
  why_not: null,
  hint: "",
  ...extra,
});

function view(extra: Partial<BoxHealthView> = {}): BoxHealthView {
  return {
    state: "ok",
    tone: "green",
    read_at: "2026-12-23T18:00:00Z",
    age_s: 60,
    needs: [],
    areas: [
      { id: "heat", label: "Heat", tone: "green", value: "CPU 91C · SSD 49C", title: "CPU 91C for one reading" },
      { id: "cpu", label: "CPU", tone: "green", value: "Load 20 of 32", title: "" },
      { id: "memory", label: "Memory", tone: "green", value: "30 of 120 GiB", title: "" },
      { id: "storage", label: "Storage", tone: "green", value: "/ 59%", title: "" },
      { id: "bloat", label: "Bloat", tone: "green", value: "0 stale", title: "" },
    ],
    details: {
      heat: { cpu_c: 90.6, nvme_c: 49 },
      cpu: { threads: 16, load1: 20.2 },
      memory: { total_b: 120 * GB, used_b: 30 * GB, used_pct: 25 },
      mounts: [
        { path: "/", fstype: "ext4", size_b: 2000 * GB, used_b: 1180 * GB, space_pct: 59, inodes: 9, inodes_used: 1, inodes_pct: 11 },
        { path: "/tmp", fstype: "tmpfs", size_b: 60 * GB, used_b: 6 * GB, space_pct: 10, inodes: 9, inodes_used: 1, inodes_pct: 11 },
      ],
    },
    history: {
      step_s: 900,
      end: null,
      cpu_c: [63.4, 80, null, 99.6],
      nvme_c: [],
      load1: [1, 90],
      mem_pct: [48, 15],
      disk_pct: [59, 59],
    },
    actions: [offer()],
    settings: [],
    setup: null,
    ...extra,
  } as unknown as BoxHealthView;
}

/** A box whose relay reads the CPU's and the GPU's busy percent. */
function busy(): BoxHealthView {
  const v = view();
  Object.assign(v.details.cpu!, { load1: 157.2, busy_pct: 94.6 });
  Object.assign(v.details.heat!, { gpu_c: 79, gpu_busy_pct: 21.3 });
  Object.assign(v.history, { cpu_busy_pct: [10, 99, 95], gpu_busy_pct: [null, 5, 81] });
  return v;
}

const tile = (v: BoxHealthView, id: string) => tileViews(v).find((one) => one.id === id)!;
const said = (v: BoxHealthView, id: string) => {
  const { value, sub, word, foot } = tile(v, id);
  return [value, sub, word, foot];
};
const draw = (v: BoxHealthView) => tilesNode(v, document.createElement("button"));
const day = (node: HTMLElement, id: string) => node.querySelector(`[data-area="${id}"] .bt-day`)?.getAttribute("d");

describe("the values", () => {
  it("says the value now and the day's lowest and highest", () => {
    const v = view();
    expect(said(v, "heat")).toEqual(["91C", "SSD 49C", null, "24 h: 63 to 100C"]);
    // The box's own thread count, never a fixed number.
    expect(said(v, "cpu")).toEqual(["20", "of 16", null, "24 h: 1 to 90"]);
    expect(said(v, "memory")).toEqual(["25%", "30 of 120 GB", null, "24 h: 15 to 48%"]);
    expect(said(v, "storage")).toEqual(["59%", "820 GB free", null, "24 h: 59%"]);
    expect(said(v, "bloat")).toEqual(["8.0 GB", "can go", null, "Old Docker images"]);
  });

  it("keeps the server's own sentence as the tile's tooltip", () => {
    expect(draw(view()).querySelector<HTMLElement>('[data-area="heat"]')!.title).toMatch(
      /^CPU 91C for one reading\nHighest reading of every 15 minutes, last 24 hours(\nHighest \d+ at about .+)?$/,
    );
  });

  it("shows the mount that is fullest, as the server judges it, with its inodes when those are", () => {
    const v = view();
    v.details.mounts![1].space_pct = 97;
    v.details.mounts![1].used_b = 58 * GB;
    expect(said(v, "storage").slice(0, 2)).toEqual(["97%", "/tmp 2.0 GB free"]);
    v.details.mounts![0].inodes_pct = 98;
    expect(said(v, "storage").slice(0, 2)).toEqual(["98%", "inodes"]);
  });

  it("falls back to the server's words when a reading lacks the numbers", () => {
    const v = view({ details: {} as BoxHealthView["details"] });
    expect(tile(v, "heat")).toMatchObject({ value: "CPU 91C · SSD 49C", sub: "", plain: true });
    expect(tile(v, "storage")).toMatchObject({ value: "/ 59%", plain: true });
    expect(tile(view({ areas: [] }), "bloat").tone).toBe("grey");
  });
});

describe("the CPU and GPU tiles", () => {
  const labels = (node: HTMLElement) => [...node.querySelectorAll(".bt-label")].map((n) => n.textContent);

  it("says each busy percent with the load and the GPU's heat beside it", () => {
    const v = busy();
    expect(labels(draw(v))).toEqual(["Heat", "CPU", "GPU", "Memory", "Disk", "Leftovers"]);
    expect(said(v, "cpu")).toEqual(["95%", "load 157", null, "24 h: 10 to 99%"]);
    expect(said(v, "gpu")).toEqual(["21%", "79C", null, "24 h: 5 to 81%"]);
    // Both on a fixed 0 to 100 scale, with no thread limit drawn.
    for (const id of ["cpu", "gpu"]) expect(tile(v, id).line).toMatchObject({ low: 0, high: 100, limit: null });
    v.details.heat!.gpu_c = null;
    expect(said(v, "gpu")[1]).toBe("");
  });

  it("takes the CPU's word from the server and keeps a full GPU green", () => {
    const v = busy();
    v.areas[1].tone = "red";
    v.details.heat!.gpu_busy_pct = 100;
    expect(tile(v, "cpu")).toMatchObject({ tone: "red", word: "Busy" });
    expect(tile(v, "gpu")).toMatchObject({ tone: "green", word: null });
  });

  it("keeps the load number and line while there is no CPU busy percent", () => {
    const v = busy();
    v.details.cpu!.busy_pct = null;
    expect([tile(v, "cpu").label, ...said(v, "cpu")]).toEqual(["Load", "157", "of 16", null, "24 h: 1 to 90"]);
    expect(tile(v, "cpu").line).toMatchObject({ limit: 16 });
  });

  it("has a GPU tile only for a box with a GPU", () => {
    const node = draw(view());
    expect(labels(node)).toEqual(["Heat", "Load", "Memory", "Disk", "Leftovers"]);
    fillTiles(node, busy());
    expect(labels(node)).toEqual(["Heat", "CPU", "GPU", "Memory", "Disk", "Leftovers"]);
    fillTiles(node, view());
    expect(node.children).toHaveLength(5);
  });

  it("keeps the GPU's day line, the order and the Clean up button through a missed reading", () => {
    const node = draw(busy());
    document.body.append(node);
    const clean = node.querySelector("button")!;
    clean.focus();
    const line = day(node, "gpu");
    expect(line).toBeTruthy();
    const missed = busy();
    missed.details.heat!.gpu_busy_pct = null;
    expect(tile(missed, "gpu")).toMatchObject({ value: "not read", sub: "", tone: "grey", word: null, foot: "24 h: 5 to 81%" });
    fillTiles(node, missed);
    expect(day(node, "gpu")).toBe(line);
    expect(node.querySelector<HTMLElement>('[data-area="gpu"]')!.dataset.tone).toBe("idle");
    expect(labels(node)).toEqual(["Heat", "CPU", "GPU", "Memory", "Disk", "Leftovers"]);
    expect(node.querySelector("button")).toBe(clean);
    expect(document.activeElement).toBe(clean);
    node.remove();
  });

  it("says there is no history yet before the first points", () => {
    const v = busy();
    Object.assign(v.history, { cpu_busy_pct: undefined, gpu_busy_pct: [null] });
    expect([said(v, "cpu"), said(v, "gpu")]).toEqual([
      ["95%", "load 157", null, "No history yet"],
      ["21%", "79C", null, "No history yet"],
    ]);
  });
});

describe("the tones", () => {
  it("takes the tone from the area and says a word that fits amber and red", () => {
    for (const tone of ["amber", "red"] as const) {
      const v = view();
      for (const area of v.areas) area.tone = tone;
      const node = draw(v);
      expect([...node.querySelectorAll(".bt-word")].map((n) => n.textContent)).toEqual([
        "Hot",
        "Busy",
        "Tight",
        "Almost full",
        "Needs a look",
      ]);
      expect([...node.children].map((n) => (n as HTMLElement).dataset.tone)).toEqual(Array(5).fill(tone === "red" ? "err" : "warn"));
      expect(node.querySelector('[data-area="storage"] .bt-foot')?.textContent).toBe("Almost full, 24 h: 59%");
    }
  });

  it("never judges a number itself: a load over the threads stays green when the area is", () => {
    expect(tile(view(), "cpu")).toMatchObject({ tone: "green", word: null });
  });
});

describe("the day line", () => {
  it("breaks at a missing point and draws a lone point as a dot", () => {
    const node = draw(view());
    expect(day(node, "heat")).toMatch(/^M0\.0 [\d.]+L64\.7 [\d.]+M194\.0 [\d.]+h\.01$/);
  });

  it("keeps a flat day flat, and draws the threads as the load's limit only", () => {
    const node = draw(view());
    const [, first, last] = day(node, "storage")!.match(/^M0\.0 ([\d.]+)L194\.0 ([\d.]+)$/)!;
    expect(first).toBe(last);
    expect(node.querySelectorAll(".bt-limit")).toHaveLength(1);
    expect(node.querySelector('[data-area="cpu"] .bt-limit')).not.toBeNull();
  });

  it("says there is no history yet, and draws no line", () => {
    const empty = { step_s: 900, end: null, cpu_c: [null], nvme_c: [], load1: [], mem_pct: [], disk_pct: [] };
    for (const history of [null, empty]) {
      const v = view({ history } as Partial<BoxHealthView>);
      expect(tileViews(v).slice(0, 4).map((one) => one.foot)).toEqual(Array(4).fill("No history yet"));
      expect(draw(v).querySelector("svg.bt-line")).toBeNull();
    }
  });
});

describe("the leftovers", () => {
  it("adds up what can run now, and hides the button when nothing can", () => {
    const two = view({ actions: [offer(), offer({ id: "tmp_litter", bytes: GB }), offer({ can_run: false, bytes: 50 * GB })] });
    expect(said(two, "bloat")).toEqual(["9.0 GB", "can go", null, "2 clean ups"]);
    const node = draw(two);
    const clean = node.querySelector("button")!;
    expect(clean.hidden).toBe(false);
    fillTiles(node, view({ actions: [offer({ can_run: false })] }));
    expect(clean.hidden).toBe(true);
    expect(node.querySelector('[data-area="bloat"]')?.textContent).toContain("Can not run now");
    fillTiles(node, view({ actions: [] }));
    expect(node.querySelector("button")).toBe(clean);
    expect(node.querySelector('[data-area="bloat"]')?.textContent).toContain("Nothing to clear up");
  });

  it("offers nothing while cleanup is off on the box, and claims nothing before the first scan", () => {
    const off = view();
    off.details.cleanup = { enabled: false } as BoxHealthView["details"]["cleanup"];
    expect(runnableOffers(off)).toEqual([]);
    const early = view({ actions: [] });
    Object.assign(early.areas[4], { tone: "grey", value: "not read" });
    expect(said(early, "bloat")).toEqual(["not read", "", null, ""]);
  });

  it("counts items when the offer has no size", () => {
    expect(said(view({ actions: [offer({ bytes: 0, count: 1204 })] }), "bloat").slice(0, 2)).toEqual(["1,204", "can go"]);
  });
});
