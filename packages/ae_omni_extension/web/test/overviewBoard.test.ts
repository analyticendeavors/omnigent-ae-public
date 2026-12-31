// The Overview summary board (2026-12-11; overviewBoard.ts): one band per area with anything in Needs you, in the
// page's area order, with its worst items as cells (overviewBand.ts, 2026-12-23), the quiet areas as chips, the list's
// own Review all, and the states before a read, with an unread source and with nothing to do. The page shell's wiring
// is in adminShell.test.ts.
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { resetAttention, setAttention } from "../src/attentionStore";
import { resetCardState } from "../src/cardState";
import { REVEAL_CARD_EVENT } from "../src/cardNav";
import { worstFirst } from "../src/needsCards";
import type { MasterReview } from "../src/needsTable";
import { openOnSocial } from "../src/overviewBand";
import { type BoardOptions, mountOverviewBoard } from "../src/overviewBoard";
import { setShortsReviewOpener } from "../src/shortsReview/nav";
import { resetTiles, setTile } from "../src/tiles";
import { item, many, overview } from "./attentionFixtures";
import css from "../src/style.css?raw";

let stop: (() => void) | null = null;
let host: HTMLElement;
const reviewListeners = new Set<() => void>();
let master: MasterReview | null = null;

function mount(extra: Partial<BoardOptions> = {}) {
  const options = {
    openTab: vi.fn(),
    openSource: vi.fn(),
    hasTab: () => true,
    review: () => master,
    onReview: (listener: () => void) => {
      reviewListeners.add(listener);
      return () => reviewListeners.delete(listener);
    },
    ...extra,
  };
  stop = mountOverviewBoard(host, options);
  return options;
}
const q = <T extends HTMLElement = HTMLElement>(sel: string) => host.querySelector<T>(sel);
const qa = (sel: string) => [...host.querySelectorAll<HTMLElement>(sel)];
const band = (area: string) => q(`.ob-band[data-area="${area}"]`)!;
const cells = (area: string) => [...band(area).querySelectorAll<HTMLElement>(".ob-cell")];
/** What a phone hides (.ob-wide) and what it alone shows (.ob-phone) are style.css's; the words of each are here. */
const endWords = (area: string) => {
  const end = band(area).querySelector(".ob-end")!;
  const said = (sel: string) => end.querySelector(sel)?.textContent;
  return { wide: said(".ob-wide") ?? said("span"), phone: end.classList.contains("ob-wide") ? null : (said(".ob-phone") ?? said("span")) };
};
const BUSY = () =>
  overview([
    ...many(2, "pr-failing"),
    item("v1", { source: "vault", kind: "vault-soon", tone: "review", url: "", title: "Key expires" }),
    item("b1", { source: "box", kind: "heat", tone: "review", url: "", title: "CPU at 98C" }),
  ]);

beforeEach(() => {
  resetTiles();
  resetAttention();
  resetCardState();
  master = null;
  reviewListeners.clear();
  document.body.innerHTML = '<div id="root"></div>';
  host = document.getElementById("root")!;
});
afterEach(() => {
  stop?.();
  stop = null;
});

describe("the states", () => {
  it("before the first read shows the heading and Reading..., no band, no chip and no Review all", () => {
    mount();
    expect(q(".ob")!.dataset.state).toBe("loading");
    expect(q(".ob-h")!.textContent).toBe("Needs you");
    expect(q(".ob-sum")!.textContent).toBe("Reading...");
    expect(qa(".ob-band, .as-chip")).toEqual([]);
    expect(q(".ob-review")!.hidden).toBe(true);
  });

  it("draws one band per area with anything in it, in the page's area order whatever is urgent", () => {
    mount();
    setAttention(BUSY());
    expect(q(".ob")!.dataset.state).toBe("busy");
    expect(qa(".ob-band").map((c) => c.dataset.area)).toEqual(["ship", "box", "cloud"]);
    expect(q(".ob-sum")!.textContent).toBe("2 urgent, 2 to review, in 3 of 3 areas");
    const ship = band("ship");
    expect(ship.getAttribute("aria-label")).toBe("Ship: 2 urgent");
    expect(ship.querySelector(".ob-head")!.getAttribute("aria-label")).toBe("Open the Ship tab");
    expect(ship.querySelector(".ob-n")!.textContent).toBe("2 items");
    expect(band("box").querySelector(".ob-n")!.textContent).toBe("1 item");
    const [first] = cells("ship");
    expect(first!.querySelector(".ob-t")!.textContent).toMatch(/^#\d+ Bump thing$/);
    expect(first!.querySelector(".ob-m")!.textContent).toBe("Checks failing · web");
    expect(first!.querySelector<HTMLElement>(".ob-st")!.dataset.tone).toBe("urgent");
    expect(cells("box")[0]!.querySelector<HTMLElement>(".ob-st")!.dataset.tone).toBe("review");
  });

  it("gives an area whose source could not be read a band that says so", () => {
    const options = mount();
    setAttention(overview([], { unknown: ["Git repos could not be read"] }));
    const [cell] = cells("ship");
    expect(cell!.classList.contains("is-unread")).toBe(true);
    const why = "Git repos could not be read. Rows may be out of date until a refresh succeeds.";
    expect(cell!.textContent).toBe(`Git repos${why}`);
    expect(cell!.title).toBe(`Git repos: ${why}`);
    expect(band("ship").getAttribute("aria-label")).toBe("Ship: Git repos could not be read");
    expect(band("ship").querySelector(".ob-n")).toBeNull();
    cell!.click();
    expect(options.openSource).toHaveBeenCalledWith("ship", "git");
  });

  it("keeps the unread cell in sight, on a phone too, when the area's other items fill the band", () => {
    mount();
    setAttention(overview(many(5, "pr-failing"), { unknown: ["GitHub issues could not be read"] }));
    expect(cells("ship").map((cell) => [cell.classList.contains("is-unread"), cell.classList.contains("ob-wide")])).toEqual([[false, false], [false, true], [true, false]]);
    expect(endWords("ship")).toEqual({ wide: "3 more", phone: "4 more" });
  });

  it("on a day with nothing to do shows only the quiet chips under Nothing needs you", () => {
    setTile({ id: "vault", health: "ok", value: "All keys fresh", note: "" });
    const options = mount();
    setAttention(overview([]));
    expect(q(".ob")!.dataset.state).toBe("calm");
    expect(q(".ob-sum")!.textContent).toBe("Every area is quiet");
    expect(qa(".ob-band")).toEqual([]);
    expect(q(".ob-quiet-lab")!.textContent).toBe("Nothing needs you");
    const chip = q('.ob-quiet .as-chip[data-area="cloud"]')!;
    expect(chip.getAttribute("aria-label")).toBe("Open the Cloud tab: nothing needs you");
    chip.click();
    expect(options.openTab).toHaveBeenCalledWith("cloud");
  });
});

describe("the controls", () => {
  it("opens the tab from the area's name and the last cell, and the tab with that item from a cell", () => {
    const options = mount();
    setAttention(BUSY());
    q('.ob-band[data-area="box"] .ob-head')!.click();
    expect(options.openTab).toHaveBeenLastCalledWith("box");
    q('.ob-band[data-area="cloud"] .ob-end')!.click();
    expect(options.openTab).toHaveBeenLastCalledWith("cloud");
    q('.ob-cell[data-id="v1"]')!.click();
    expect(options.openSource).toHaveBeenCalledWith("cloud", "vault", expect.objectContaining({ id: "v1" }));
  });

  it("draws no button for an area without a tab, so nothing looks clickable that does nothing", () => {
    mount({ hasTab: () => false });
    setAttention(overview([...BUSY().items, ...many(3, "pr-ready", { tone: "review" })]));
    expect(qa(".ob-band").length).toBe(3);
    expect(qa(".ob-grid button")).toEqual([]);
    expect(qa(".ob-grid .ob-chev")).toEqual([]);
    expect(qa(".ob-end").map((end) => end.textContent)).toEqual(["2 more3 more"]);
  });

  it("gives the focus back to the same item after a redraw", () => {
    mount();
    setAttention(BUSY());
    for (const sel of ['.ob-cell[data-id="v1"]', '.ob-band[data-area="cloud"] .ob-end']) {
      q(sel)!.focus();
      setAttention(BUSY());
      expect(document.activeElement).toBe(q(sel));
    }
  });

  it("offers the list's master Review all with its count, follows the list's draws, and hides it when there is none", async () => {
    const run = vi.fn(async () => undefined);
    master = { total: 3, title: "Start one chat per kind", run };
    mount();
    setAttention(BUSY());
    const review = q(".ob-review")!;
    expect(review.hidden).toBe(false);
    expect(review.textContent).toBe("Review all 3");
    review.click();
    await Promise.resolve();
    expect(run).toHaveBeenCalledWith(review, q(".ob-note"));
    master = { ...master, total: 5 };
    for (const listener of reviewListeners) listener();
    expect(review.textContent).toBe("Review all 5");
    master = null;
    for (const listener of reviewListeners) listener();
    expect(review.hidden).toBe(true);
  });
});

describe("fix round 1 (2026-12-11)", () => {
  it("says a failed first read failed, in the list's words, instead of Reading... for ever", () => {
    mount();
    setAttention(null, new Error("HTTP 502"));
    expect(q(".ob")!.dataset.state).toBe("error");
    expect(q(".ob-sum")!.textContent).toBe("Needs you could not be read (HTTP 502). Reload the page to try again.");
    expect(qa(".ob-band, .as-chip")).toEqual([]);
    expect(q(".ob-review")!.hidden).toBe(true);
    setAttention(BUSY());
    expect(q(".ob")!.dataset.state).toBe("busy");
  });

  it("gives the focus back to a quiet chip after a redraw, to the area's band when it turned busy, and to the heading when it is gone", () => {
    setTile({ id: "vault", health: "ok", value: "All keys fresh", note: "" });
    setTile({ id: "boxhealth", health: "ok", value: "Box OK", note: "" });
    mount();
    setAttention(overview([]));
    q('.ob-quiet .as-chip[data-area="cloud"]')!.focus();
    setAttention(overview([]));
    expect(document.activeElement).toBe(q('.ob-quiet .as-chip[data-area="cloud"]'));
    setAttention(BUSY());
    expect(document.activeElement).toBe(q('.ob-band[data-area="cloud"] .ob-head'));
    setAttention(overview([]));
    expect(document.activeElement).toBe(q('.ob-quiet .as-chip[data-area="cloud"]'));
    resetTiles();
    setAttention(overview([]));
    expect(document.activeElement).toBe(q(".ob-h"));
  });

  it("moves a focused item's focus to its area's name when it left, and to the quiet chip when the area turns quiet", () => {
    setTile({ id: "vault", health: "ok", value: "All keys fresh", note: "" });
    mount();
    const soon = (id: string) => item(id, { source: "vault", kind: "vault-soon", tone: "review", url: "", title: "Key expires" });
    setAttention(overview([soon("v1"), soon("v2")]));
    q('.ob-cell[data-id="v1"]')!.focus();
    setAttention(overview([soon("v2")]));
    expect(document.activeElement).toBe(q('.ob-band[data-area="cloud"] .ob-head'));
    q('.ob-cell[data-id="v2"]')!.focus();
    setAttention(overview(many(2, "pr-failing")));
    expect(document.activeElement).toBe(q('.ob-quiet .as-chip[data-area="cloud"]'));
  });
});

describe("a band's items", () => {
  const community = item("community:1", { source: "community", kind: "community-new", tone: "review", title: "Skin request", url: "https://github.com/contoso/skins/issues/3" });
  const ready = (n: number) => many(n, "pr-ready", { tone: "review" });

  it("are the three worst, urgent first and then in the tab's order (From the community first on Ship)", () => {
    mount();
    setAttention(overview([...ready(2), community, ...many(1, "pr-failing")]));
    expect(cells("ship").map((cell) => cell.dataset.id)).toEqual(["pr-failing-1", "community:1", "pr-ready-1"]);
  });

  it("show two on a phone, and the last cell counts what is left at each width", () => {
    mount();
    setAttention(overview(ready(3)));
    expect(cells("ship").map((cell) => cell.classList.contains("ob-wide"))).toEqual([false, false, true]);
    expect(endWords("ship")).toEqual({ wide: "Open tab", phone: "1 more" });
    setAttention(overview(ready(5)));
    expect(endWords("ship")).toEqual({ wide: "2 more", phone: "3 more" });
    // With nothing left, a phone has the chevron beside the name only.
    setAttention(overview(ready(2)));
    expect(endWords("ship")).toEqual({ wide: "Open tab", phone: null });
  });

  it("leave out what a working chat holds, so cells and count follow the tab badge", () => {
    mount();
    const [held, ...rest] = ready(2);
    setAttention(overview([{ ...held!, working: { session_id: "s", title: "t", path: "/c/s", status: "working" } }, ...rest]));
    expect(cells("ship").map((cell) => cell.dataset.id)).toEqual(["pr-ready-2"]);
    expect(band("ship").querySelector(".ob-n")!.textContent).toBe("1 item");
  });

  it("say when a post is due and which tasks a stream has open, without the time on the list", () => {
    mount();
    const first_seen = "2026-11-01T08:00:00Z";
    setAttention(
      overview([
        item("social:p1", { source: "social", kind: "post-overdue", title: "linkedin expert post", meta: "due today, not posted", url: "", first_seen }),
        item("streams:ae", { source: "streams", kind: "stream-tasks", title: "AE Thu Jan 7: 4 tasks open", meta: "In 3 days", url: "", first_seen, tasks: ["Thumbnail", "Guest confirm", "Title", "Post"] }),
      ]),
    );
    expect(cells("social").map((cell) => cell.querySelector(".ob-t")!.textContent)).toEqual(["LinkedIn expert post", "AE Thu Jan 7: 4 tasks open"]);
    expect(cells("social").map((cell) => cell.querySelector(".ob-m")!.textContent)).toEqual(["Not posted · due today", "Tasks open · In 3 days · Thumbnail, Guest confirm and 2 more"]);
  });
});

describe("an item on the Social tab, which draws its own page", () => {
  const pressed: string[] = [];
  const panel = (...ids: string[]) => {
    pressed.length = 0;
    host.replaceChildren(...ids.map((id) => {
      const node = Object.assign(document.createElement("button"), { onclick: () => pressed.push(id) });
      node.dataset.open = id;
      return node;
    }));
    return host;
  };

  it("opens through the tab's own button for it, and its place when the tab lists it nowhere", () => {
    const post = item("social:p1", { source: "social", kind: "post-overdue", slot: "p1" });
    openOnSocial(panel("place:posts", "post:p1"), "social", post);
    openOnSocial(host, "social", { ...post, slot: "gone" });
    openOnSocial(host, "social");
    expect(pressed).toEqual(["post:p1", "place:posts", "place:posts"]);
    openOnSocial(panel("place:streams", "stream:ae-1", "place:shorts", "place:comments"), "streams", item("streams:ae-1", { source: "streams", kind: "stream-tasks" }));
    openOnSocial(host, "studio", item("studio:ep1", { source: "studio", kind: "studio-link" }));
    openOnSocial(host, "social", item("social:yt-comments", { source: "social", kind: "yt-comments" }));
    expect(pressed).toEqual(["stream:ae-1", "place:shorts", "place:comments"]);
  });

  it("opens a Shorts review with its own opener", () => {
    const opener = vi.fn();
    const drop = setShortsReviewOpener(opener);
    openOnSocial(panel("place:shorts"), "shorts", item("shorts:A8xUkFbP-Es", { source: "shorts", kind: "shorts-review" }));
    drop();
    expect(opener).toHaveBeenCalledWith("A8xUkFbP-Es", { at: "first" });
    expect(pressed).toEqual([]);
  });
});

describe("fix round 2 (2026-12-23)", () => {
  /** A Social tab's buttons, and a Shorts review over them with one folded field. */
  const review = (value: string) => {
    host.innerHTML = '<div class="srv"><details><summary>Banner</summary><details><input type="text" value="saved"></details></details></div>';
    const input = host.querySelector("input")!;
    input.value = value;
    return input;
  };

  it("never redraws a Shorts review over text that is not saved, and opens the folds around the field", () => {
    const opener = vi.fn();
    const drop = setShortsReviewOpener(opener);
    const input = review("typed");
    openOnSocial(host, "shorts", item("shorts:A8xUkFbP-Es", { source: "shorts", kind: "shorts-review" }));
    expect(opener).not.toHaveBeenCalled();
    expect([...host.querySelectorAll("details")].map((fold) => fold.open)).toEqual([true, true]);
    expect(document.activeElement).toBe(input);
    const left = vi.fn();
    host.addEventListener(REVEAL_CARD_EVENT, left);
    input.value = "saved";
    openOnSocial(host, "shorts", item("shorts:A8xUkFbP-Es", { source: "shorts", kind: "shorts-review" }));
    drop();
    expect(opener).toHaveBeenCalledOnce();
    // The review about to be shown is not closed first.
    expect(left).not.toHaveBeenCalled();
    host.removeEventListener(REVEAL_CARD_EVENT, left);
  });

  it("puts the channel switch on Both when the asked post is not found, and leaves it when the tab asks first", () => {
    const pressed: string[] = [];
    const tab = (switches: boolean) => {
      pressed.length = 0;
      host.innerHTML = '<button data-open="filter:all" aria-pressed="false"></button><button data-open="place:posts"></button>';
      const [both, place] = [...host.querySelectorAll("button")];
      place!.onclick = () => pressed.push("place");
      both!.onclick = () => {
        pressed.push("both");
        if (!switches) return;
        both!.setAttribute("aria-pressed", "true");
        const post = Object.assign(document.createElement("button"), { onclick: () => pressed.push("post") });
        post.dataset.open = "post:p1";
        host.append(post);
      };
    };
    const post = item("social:p1", { source: "social", kind: "post-overdue", slot: "p1" });
    tab(true);
    openOnSocial(host, "social", post);
    expect(pressed).toEqual(["both", "post"]);
    tab(false);
    openOnSocial(host, "social", post);
    expect(pressed).toEqual(["both"]);
  });

  const alert = (id: string, worst: string) =>
    item(id, { source: "git", kind: "alerts-fix", tone: "urgent", title: id, meta: `repo · ${worst ? `worst is ${worst}` : "2 alerts"}` });

  it("lists urgent alerts worst first and moves nothing else", () => {
    const rows = [alert("none", ""), alert("mod", "moderate"), item("pr", { source: "git", tone: "urgent" }), alert("high", "high"), alert("low", "low"), alert("crit", "Critical")];
    expect(worstFirst(rows).map((row) => row.id)).toEqual(["crit", "high", "pr", "mod", "low", "none"]);
    mount();
    setAttention(overview([alert("mod", "moderate"), alert("high", "high")]));
    expect(cells("ship").map((cell) => cell.dataset.id)).toEqual(["high", "mod"]);
  });

  it("lands N more on the first item this width does not show", () => {
    const options = mount();
    setAttention(overview(many(5, "pr-failing")));
    const ids = worstFirst(overview(many(5, "pr-failing")).items).map((row) => row.id);
    const press = () => band("ship").querySelector<HTMLButtonElement>(".ob-end")!.click();
    press();
    // A phone hides the third cell (style.css's container rule, which jsdom does not apply).
    band("ship").querySelector<HTMLElement>(".ob-cell.ob-wide")!.style.display = "none";
    press();
    expect(vi.mocked(options.openSource).mock.calls.map((call) => call[2]?.id)).toEqual([ids[3], ids[2]]);
    expect(options.openTab).not.toHaveBeenCalled();
  });

  it("lets a cell's second line take two lines at every width, and its title on a narrow page", () => {
    expect(css).toMatch(/\.ob-m \{\s*display: -webkit-box;[^}]*-webkit-line-clamp: 2;/);
    expect(css).toMatch(/@container ob \(width <= 860px\) \{\s*\.ob-t \{[^}]*-webkit-line-clamp: 2;/);
  });

  it("lets a snoozed title take two lines on a phone", () => {
    expect(css).toMatch(/@media \(max-width: 520px\) \{(?:(?!@media)[\s\S])*\.nt-fbar\[data-bar="snoozed"\] \.nt-fbar-ft > b \{[^}]*-webkit-line-clamp: 2;/);
  });
});

describe("the layout rules in style.css", () => {
  it("are container queries on the board: the area on top under 940 px, stacked cells under 700 px, two columns from 1,900 px", () => {
    expect(css).toMatch(/\.ob \{[^}]*container-type: inline-size;[^}]*container-name: ob;/);
    expect(css).toMatch(/\.ob-band \{[^}]*grid-template-columns: 176px minmax\(0, 1fr\);/);
    expect(css).toMatch(/@container ob \(width < 940px\) \{\s*\.ob-band \{\s*grid-template-columns: minmax\(0, 1fr\);/);
    expect(css).toMatch(/@container ob \(width < 700px\) \{\s*\.ob \.ob-wide \{\s*display: none;/);
    expect(css).toMatch(/@container ob \(width >= 1900px\) \{\s*\.ob-grid \{\s*grid-template-columns: repeat\(2, minmax\(0, 1fr\)\);/);
  });

  it("gives every board control 44 px on a touch screen (a cell is always taller)", () => {
    expect(css).toMatch(/\.ob-cell \{[^}]*min-height: 58px;/);
    expect(css).toMatch(/@media \(pointer: coarse\) \{\s*\.ob-head,\s*\.ob-end,\s*\.ob \.as-chip,\s*\.ob-review \{\s*min-height: 44px;/);
  });
});
