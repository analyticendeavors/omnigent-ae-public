// The Services tab (cardsPanel.ts): the bands and their counts, the rows, the switch with its Undo, a 409, focus,
// labels, Hide for me only, and what an old, failed or unreadable answer says.
import type { ExtensionContext } from "@omnigent/extension-sdk";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { AeRequestError } from "../src/api";
import { type CardsAnswer, cardHidden, getCards, resetCardState, setCards, setHidden } from "../src/cardState";
import { CHECK_AFTER_MS, FROZEN, INTRO, offWords, onWords, type OpenCardsPanel, openCardsPanel } from "../src/cardsPanel";
import { type CardId, doingText } from "../src/board";
import { resetTiles, serverOld, setTile, staleTile, type Tile, type TileId } from "../src/tiles";

const field = (env: string, status: "set" | "missing") => ({
  label: `Label of ${env}`,
  env,
  kind: "text" as const,
  hint: "A plain hint.",
  env_only: false,
  status,
});
const card = (id: string, group: "ship" | "box" | "cloud" | "money", over: object = {}) => ({
  id,
  name: `Name ${id}`,
  group,
  description: `About ${id}`,
  sources: [] as string[],
  on: true,
  default_on: true,
  changed_by: null,
  changed_at: null,
  fields: [field(`ENV_${id.toUpperCase()}`, "missing")],
  ...over,
});
const answer = (over: Partial<CardsAnswer> = {}): CardsAnswer => ({
  revision: 4,
  state_ok: true,
  cards: [
    card("deploys", "ship"),
    card("git", "ship", { on: false, changed_by: "owner@example.com", changed_at: "2026-11-07T10:00:00Z" }),
    card("box", "box"),
    card("vault", "cloud", { fields: [field("AE_VAULT_NAME", "set")] }),
    card("accounts", "money"),
  ],
  ...over,
});

function context(request: ReturnType<typeof vi.fn>, stored?: unknown) {
  const set = vi.fn().mockResolvedValue(undefined);
  const ctx = {
    server: { request },
    storage: { user: { get: vi.fn().mockResolvedValue(stored), set } },
    navigation: { openExternal: vi.fn().mockResolvedValue(undefined) },
  } as unknown as ExtensionContext;
  return { ctx, set };
}

const opened: OpenCardsPanel[] = [];
function open(ctx: ExtensionContext, options: Partial<Parameters<typeof openCardsPanel>[1]> = {}) {
  const host = document.createElement("div");
  document.body.append(host);
  const panel = openCardsPanel(ctx, { into: host, ...options });
  opened.push(panel);
  return panel;
}
const rowOf = (id: string) => document.querySelector<HTMLElement>(`[data-card="${id}"]`)!;
const headOf = (id: string) => rowOf(id).querySelector<HTMLButtonElement>(".ae-card-row-head")!;
const switchOf = (id: string) => rowOf(id).querySelector<HTMLButtonElement>(".ae-card-switch")!;
const setupOf = (id: string) => rowOf(id).querySelector<HTMLElement>(".ae-card-setup")!;
const eyeOf = (id: string) => rowOf(id).querySelector<HTMLButtonElement>(".cs-eye")!;
const doing = (id: string) => rowOf(id).querySelector(".cs-doing")!.textContent;
const tags = (id: string) => [...rowOf(id).querySelectorAll(".ae-card-chip")].map((n) => n.textContent);
const messageOf = (id: string) => rowOf(id).querySelector<HTMLElement>(".cs-row-msg")!;
const note = () => document.querySelector<HTMLElement>(".ae-cards-note")!;
const offLine = () => document.querySelector(".cs-off-text")!.textContent;
const undo = () => document.querySelector<HTMLButtonElement>(".cs-undo")!;
const openRows = () => [...document.querySelectorAll<HTMLElement>("[data-card]")].filter((n) => !n.querySelector<HTMLElement>(".ae-card-setup")!.hidden).map((n) => n.dataset.card);
const flush = () => new Promise((resolve) => setTimeout(resolve, 0));
const ok = (body: unknown) => ({ ok: true, status: 200, body });
const conflict = (current: CardsAnswer) => ({ ok: false, status: 409, body: { error: { code: "cards_changed_elsewhere", message: "m", current } } });
const withCards = (over: Record<string, object>, revision: number): CardsAnswer =>
  answer({ revision, cards: answer().cards.map((c) => ({ ...c, ...over[c.id] })) });
const key = (target: EventTarget, name: string) => target.dispatchEvent(new KeyboardEvent("keydown", { key: name, bubbles: true, cancelable: true }));

/** Reads answer *read* (the first cards by default); each write takes the next of *writes*. */
function server(writes: unknown[] = [], read: () => unknown = () => ok(getCards() ?? answer())) {
  const posts: unknown[] = [];
  const request = vi.fn(async ({ method, body }: { method: string; body?: unknown }) => {
    if (method === "GET") return read();
    posts.push(body);
    const next = writes.shift();
    if (next instanceof Error) throw next;
    return await next;
  });
  return { request: request as unknown as ReturnType<typeof vi.fn>, posts };
}

beforeEach(() => {
  resetCardState();
  resetTiles();
  document.body.replaceChildren();
});
afterEach(() => {
  for (const panel of opened.splice(0)) panel.close();
  document.body.replaceChildren();
});

describe("the bands", () => {
  it("lists the cards under their area in the board's order, with the intro line", () => {
    setCards(answer());
    open(context(server().request).ctx);
    expect(document.body.textContent).toContain(INTRO);
    expect(document.querySelector(".ae-cards-page")!.getAttribute("aria-label")).toBe("Services");
    expect([...document.querySelectorAll(".cs-band h3")].map((n) => n.textContent)).toEqual(["Ship", "Box", "Cloud", "Spend"]);
    const ids = [...document.querySelectorAll<HTMLElement>("[data-card]")].map((n) => n.dataset.card);
    expect(ids).toEqual(["deploys", "git", "box", "vault", "accounts"]);
  });

  it("counts the cards that are on, and a card hidden for this viewer is still on", () => {
    expect([onWords(1, 1), onWords(0, 1), onWords(2, 2), onWords(3, 3), onWords(2, 3), onWords(0, 3)]).toEqual(["On", "Off", "Both on", "All 3 on", "2 of 3 on", "0 of 3 on"]);
    setCards(answer());
    setHidden(["vault"]);
    open(context(server().request).ctx);
    const counts = () => [...document.querySelectorAll(".cs-count")].map((n) => n.textContent);
    expect(counts()).toEqual(["1 of 2 on", "On", "On", "On"]);
    setCards(withCards({ git: { on: true } }, 5));
    expect(counts()[0]).toBe("Both on");
  });
});

describe("a row", () => {
  it("says what the card does now, or who turned it off, or what it still needs", () => {
    const year = new Date().getFullYear();
    setCards(withCards({ git: { changed_at: `${year}-11-07T10:00:00Z` } }, 4));
    open(context(server().request).ctx, { notSetUp: (id) => id === "box", doing: (id) => (id === "deploys" ? "No hold" : "") });
    expect(doing("deploys")).toBe("No hold");
    expect(doing("git")).toBe("Turned off by owner on Nov 7");
    expect(headOf("git").title).toContain("owner@example.com");
    expect(doing("box")).toBe("Not set up: Label of ENV_BOX is empty");
    // Nothing read yet is not "fine", and not "off" either.
    expect(doing("vault")).toBe("Not read yet");
    expect([tags("deploys"), tags("git"), tags("box")]).toEqual([[], [], ["Needs setup"]]);
  });

  it("names the year of an older switch, and never a field that has a default", () => {
    setCards(withCards({
      git: { changed_at: "2024-11-07T10:00:00Z" },
      box: { fields: [{ ...field("A", "missing"), default: "x" }, field("B", "missing")] },
    }, 4));
    open(context(server().request).ctx, { notSetUp: (id) => id === "box" });
    expect(doing("git")).toContain("2024");
    expect(doing("box")).toBe("Not set up: Label of B is empty");
  });

  it("opens below itself, one at a time, and closes on a second press", () => {
    setCards(answer());
    open(context(server().request).ctx);
    expect(openRows()).toEqual([]);
    headOf("vault").click();
    expect(openRows()).toEqual(["vault"]);
    expect(headOf("vault").getAttribute("aria-expanded")).toBe("true");
    expect(document.getElementById(headOf("vault").getAttribute("aria-controls")!)).toBe(setupOf("vault"));
    headOf("box").click();
    expect(openRows()).toEqual(["box"]);
    expect(document.activeElement).toBe(headOf("box"));
    headOf("box").click();
    expect(openRows()).toEqual([]);
  });

  it("shows what the card is, what Off does for it, and its setup with a copy button and the hint", () => {
    setCards(answer());
    open(context(server().request).ctx);
    headOf("vault").click();
    const text = setupOf("vault").textContent!;
    expect(text).toContain("About vault");
    expect(text).toContain("the box still reads the vault every day");
    expect(text).toContain("The one setting is set on the server.");
    expect(setupOf("vault").querySelector("code")!.textContent).toBe("AE_VAULT_NAME");
    expect(setupOf("vault").querySelector("[data-hint]")!.getAttribute("data-hint")).toBe("A plain hint.");
    expect(setupOf("vault").querySelector('[aria-label="Copy the variable name AE_VAULT_NAME"]')).not.toBeNull();
    // Deploys keeps answering its server routes when it is off (admin-center.md).
    expect(setupOf("deploys").textContent).toContain("scripts and chats that use it keep working");
    const off = { ...answer().cards[0]!, on: false };
    expect(offWords(off)).toBe("It is off for everyone. Scripts and chats that use it keep working.");
    expect(offWords({ ...off, id: "git" })).toBe("It is off for everyone. Its background reads have stopped.");
  });

  it("promises that the reads stop only where the server stops them", () => {
    const row = answer().cards[0]!;
    const stops = ["deploys", "git", "livestreams", "shorts_related", "social", "box", "home-security", "compute", "vault", "decision", "accounts", "presets", "azure", "credit"]
      .filter((id) => offWords({ ...row, id }).includes("stops its background reads"));
    expect(stops).toEqual(["git", "home-security"]);
    // They share one read of Databricks, and cost targets read Azure and Fabric by themselves.
    expect(offWords({ ...row, id: "credit" })).toContain("Databricks is still read while Compute is on");
    expect(offWords({ ...row, id: "compute" })).toContain("Databricks while Databricks credit is on");
    expect(offWords({ ...row, id: "azure" })).toContain("Azure is still read for cost targets");
  });

  it("closes on Escape with the focus on the row, from a field and from the page body", () => {
    setCards(answer());
    open(context(server().request).ctx);
    headOf("vault").click();
    setupOf("vault").querySelector<HTMLButtonElement>(".ae-card-docs")!.focus();
    key(document.activeElement!, "Escape");
    expect(openRows()).toEqual([]);
    expect(document.activeElement).toBe(headOf("vault"));
    headOf("vault").click();
    (document.activeElement as HTMLElement).blur();
    key(document.body, "Escape");
    expect(openRows()).toEqual([]);
    // Another tab's Escape is not ours.
    headOf("vault").click();
    document.querySelector<HTMLElement>(".ae-cards-page")!.parentElement!.hidden = true;
    key(document.body, "Escape");
    expect(openRows()).toEqual(["vault"]);
  });

  it("leaves the first Escape to an open tip", () => {
    setCards(answer());
    open(context(server().request).ctx);
    headOf("vault").click();
    const tip = setupOf("vault").querySelector<HTMLButtonElement>(".ae-hint-btn")!;
    tip.focus();
    expect(tip.getAttribute("aria-expanded")).toBe("true");
    key(tip, "Escape");
    expect(tip.getAttribute("aria-expanded")).toBe("false");
    expect(openRows()).toEqual(["vault"]);
  });

  it("opens on the focus card, and at a card from its gear, with the Setup part open for a phone", async () => {
    setCards(answer());
    const panel = open(context(server().request).ctx, { focus: "vault" });
    await flush();
    expect(openRows()).toEqual(["vault"]);
    expect(setupOf("vault").hasAttribute("data-setup-open")).toBe(true);
    panel.show("git");
    expect(openRows()).toEqual(["git"]);
    expect(document.activeElement).toBe(headOf("git"));
  });

  it("folds the Setup part behind its button on a phone, and opens it when a field takes the focus", () => {
    setCards(answer());
    open(context(server().request).ctx);
    headOf("vault").click();
    const button = setupOf("vault").querySelector<HTMLButtonElement>(".cs-setup-btn")!;
    expect(button.getAttribute("aria-expanded")).toBe("false");
    button.click();
    expect(button.getAttribute("aria-expanded")).toBe("true");
    button.click();
    expect(setupOf("vault").hasAttribute("data-setup-open")).toBe(false);
    setupOf("vault").querySelector<HTMLButtonElement>(".ae-card-copy")!.focus();
    expect(button.getAttribute("aria-expanded")).toBe("true");
  });

  it("keeps the open row, the focus and an open tip through a poll, and follows the tiles", () => {
    setCards(answer());
    open(context(server().request).ctx, { doing: (id) => doingText(id as never) });
    headOf("vault").click();
    const tip = setupOf("vault").querySelector<HTMLButtonElement>(".ae-hint-btn")!;
    tip.focus();
    const before = rowOf("vault");
    setTile({ id: "vault", value: "161", note: "", health: "ok", summary: "161 vault secrets" });
    setCards(withCards({ deploys: { on: false } }, 5));
    expect(doing("vault")).toBe("161 vault secrets");
    expect(rowOf("vault")).toBe(before);
    expect(openRows()).toEqual(["vault"]);
    expect(document.activeElement).toBe(tip);
    expect(tip.getAttribute("aria-expanded")).toBe("true");
  });

  it("says when a card's own reading is old, with the time", () => {
    setCards(answer());
    open(context(server().request).ctx, { doing: (id) => doingText(id as never) });
    const tile: Tile = { id: "vault", value: "161", note: "", health: "ok", summary: "161 vault secrets" };
    const at = new Date();
    at.setHours(0, 5, 0, 0);
    setTile(tile, at.getTime());
    setTile(staleTile(tile, new Error("down")), at.getTime());
    expect(doing("vault")).toBe(`161 vault secrets. Not refreshed since ${at.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" })}`);
    setTile(tile);
    expect(doing("vault")).toBe("161 vault secrets");
  });

  it("does not move the time of old words when the page draws again, and uses the server's own time", () => {
    const at = new Date();
    at.setHours(0, 5, 0, 0);
    const time = at.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
    const tile: Tile = { id: "credit", value: "$100 left", note: "", health: "ok" };
    setTile(tile, at.getTime());
    setTile(serverOld(tile, true, null));
    setTile(serverOld(tile, true, null));
    expect(doingText("credit")).toBe(`$100 left. Not refreshed since ${time}`);
    setTile(serverOld({ id: "vault", value: "3", note: "", health: "ok" }, true, at.toISOString()), Date.now());
    expect(doingText("vault")).toBe(`3. Not refreshed since ${time}`);
  });

  it("names the tile that was not read, and what was only partly read", () => {
    const put = (id: TileId, over: Partial<Tile>) => setTile({ id, value: "", note: "", health: "idle", ...over });
    const says = (id: CardId) => doingText(id);
    put("hold", { value: "No hold" });
    put("release", { value: "Unknown", note: "could not be read" });
    expect(says("deploys")).toBe("No hold, Release could not be read");
    put("hold", { value: "Unknown", note: "should have ended" });
    expect(says("deploys")).toContain("Deploy hold should have ended");
    put("release", { value: "Unknown", note: "Reading..." });
    expect(says("deploys")).toContain("Reading...");
    put("fabric", { value: "0 of 3 on", summary: "Fabric 0 of 3 on", also: "1 not read" });
    put("databricks", { value: "Not set up", notSetUp: true });
    expect(says("compute")).toBe("Fabric 0 of 3 on, 1 not read, Databricks not set up");
    // The runs and the chats share one card: each is named by what it is, and the runs keep their period.
    const chats = { value: "5 chats", summary: "5 chats, $1,000 in 30 days" };
    const runs = { value: "12 runs", summary: "12 runs", period: "in 30 days" };
    const unread = { value: "Unknown", summary: undefined, note: "could not be read" };
    put("presets", runs);
    put("family", chats);
    expect(says("presets")).toBe("12 runs, 5 chats, $1,000 in 30 days");
    put("family", unread);
    expect(says("presets")).toBe("12 runs in 30 days, Chat costs could not be read");
    put("family", chats);
    put("presets", unread);
    expect(says("presets")).toBe("Presets could not be read, 5 chats, $1,000 in 30 days");
  });

  it("gives every control a name with the card or the variable in it", () => {
    setCards(answer());
    open(context(server().request).ctx, { focus: "vault" });
    const controls = document.querySelectorAll<HTMLElement>("button");
    expect(controls.length).toBeGreaterThan(10);
    for (const control of controls) {
      const named = control.getAttribute("aria-label") || control.textContent || control.getAttribute("title");
      expect(named?.trim(), control.outerHTML).toBeTruthy();
    }
    expect(headOf("vault").textContent).toBe("Name vault");
    expect(switchOf("vault").getAttribute("aria-label")).toBe("Name vault for everyone");
    // The tag is heard with the switch and with the row.
    setHidden(["vault"]);
    expect(document.getElementById(switchOf("vault").getAttribute("aria-describedby")!)!.textContent).toBe("Hidden for you");
  });

  it("opens the public guide through the host, and shows the address when that is refused", async () => {
    setCards(answer());
    const { ctx } = context(server().request);
    open(ctx, { focus: "vault" });
    const docs = setupOf("vault").querySelector<HTMLButtonElement>(".ae-card-docs")!;
    docs.click();
    expect(ctx.navigation.openExternal).toHaveBeenCalledWith("https://github.com/analyticendeavors/omnigent-ae-public/blob/main/docs/features/admin-center.md");
    (ctx.navigation.openExternal as ReturnType<typeof vi.fn>).mockRejectedValue(new Error("not allowed"));
    docs.click();
    await flush();
    expect(setupOf("vault").textContent).toContain("Could not open the guide from here");
  });
});

describe("Close at the end of an opened row", () => {
  it("closes the row it names and puts the focus on it", () => {
    setCards(answer());
    open(context(server().request).ctx);
    headOf("vault").click();
    const close = setupOf("vault").querySelector<HTMLButtonElement>(".cs-close")!;
    expect(setupOf("vault").lastElementChild).toBe(close);
    expect([close.textContent, close.getAttribute("aria-label")]).toEqual(["Close", "Close Name vault"]);
    const into = vi.fn();
    headOf("vault").scrollIntoView = into;
    close.focus();
    close.click();
    expect([openRows(), document.activeElement, into.mock.calls.length]).toEqual([[], headOf("vault"), 1]);
  });
});

describe("Hide for me only", () => {
  it("is a button with words in the opened row; the card keeps its place with a tag", () => {
    setCards(answer());
    const { ctx, set } = context(server().request);
    open(ctx);
    headOf("box").click();
    expect(eyeOf("box").textContent).toBe("Hide for me only");
    eyeOf("box").focus();
    eyeOf("box").click();
    expect(set).toHaveBeenCalledWith("cards.hidden", ["box"]);
    expect(cardHidden("box")).toBe(true);
    expect(tags("box")).toEqual(["Hidden for you"]);
    expect(eyeOf("box").textContent).toBe("Show it to me again");
    expect(eyeOf("box").getAttribute("aria-label")).toBe("Show it to me again: Name box");
    expect(setupOf("box").textContent).toContain("Everyone else still sees it.");
    expect(document.activeElement).toBe(eyeOf("box"));
    eyeOf("box").click();
    expect(set).toHaveBeenLastCalledWith("cards.hidden", []);
    expect(tags("box")).toEqual([]);
  });

  it("claims neither on nor off in the opened row while the state is not known", async () => {
    setCards(answer());
    setHidden(["vault"]);
    let down = false;
    const made = server([new Error("Connection lost.")], () => {
      if (down) throw new Error("Connection lost.");
      return ok(answer());
    });
    open(context(made.request).ctx);
    await flush();
    const said = () => [".cs-hidden-note", ".cs-offmeans"].map((part) => rowOf("vault").querySelector(part)!.textContent);
    expect(said()).toEqual(["Hidden for you only. Everyone else still sees it.", expect.stringContaining("Turning it off for everyone")]);
    down = true;
    switchOf("vault").click();
    await flush();
    expect(said()).toEqual(["Hidden for you.", "It is not known yet whether it is on or off for everyone."]);
    setCards(withCards({ vault: { on: false } }, 5));
    expect(said()).toEqual(["Hidden for you. It is off for everyone too.", expect.stringContaining("It is off for everyone.")]);
  });

  it("does not say everyone else sees a card that is off", () => {
    setCards(answer());
    setHidden(["git"]);
    open(context(server().request).ctx);
    expect(setupOf("git").textContent).toContain("Hidden for you. It is off for everyone too.");
    expect(setupOf("git").textContent).not.toContain("still sees it");
  });
});

describe("the switch", () => {
  it("posts with the revision held, redraws from the answer and offers Undo", async () => {
    setCards(answer());
    const { request, posts } = server([ok(withCards({ vault: { on: false } }, 5))]);
    open(context(request).ctx);
    await flush();
    switchOf("vault").click();
    await flush();
    expect(request).toHaveBeenCalledWith({ method: "POST", path: "/v1/ae/cards/state", body: { id: "vault", on: false, revision: 4 } });
    expect(posts).toHaveLength(1);
    expect(getCards()!.revision).toBe(5);
    expect(switchOf("vault").getAttribute("aria-checked")).toBe("false");
    expect(rowOf("vault").hasAttribute("data-off")).toBe(true);
    expect(offLine()).toBe("Name vault is off for everyone. The box still reads the vault every day.");
    expect(undo().hidden).toBe(false);
    expect(document.activeElement).toBe(switchOf("vault"));
  });

  it("says what stays for a card whose server routes keep answering, and draws no line for a card turned on", async () => {
    setCards(answer());
    open(context(server([ok(withCards({ deploys: { on: false } }, 5)), ok(withCards({ deploys: { on: false }, git: { on: true } }, 6))]).request).ctx);
    await flush();
    switchOf("deploys").click();
    await flush();
    expect(offLine()).toBe("Name deploys is off for everyone. Scripts and chats that use it keep working.");
    // The next switch takes the line away.
    switchOf("git").click();
    await flush();
    expect(offLine()).toBe("");
    expect(undo().hidden).toBe(true);
  });

  it("ignores a second press while one runs, and keeps the focus on the switch", async () => {
    setCards(answer());
    let release: (value: unknown) => void = () => {};
    const { request, posts } = server([new Promise((resolve) => { release = resolve; })]);
    open(context(request).ctx);
    await flush();
    switchOf("vault").focus();
    switchOf("vault").click();
    switchOf("vault").click();
    switchOf("box").click();
    await flush();
    expect(posts).toHaveLength(1);
    expect(switchOf("vault").getAttribute("aria-busy")).toBe("true");
    expect(switchOf("box").getAttribute("aria-disabled")).toBe("true");
    release(ok(withCards({ vault: { on: false } }, 5)));
    await flush();
    expect(switchOf("vault").hasAttribute("aria-busy")).toBe(false);
    expect(switchOf("vault").getAttribute("aria-checked")).toBe("false");
  });

  it("leaves the focus where the person moved it while the change was in flight", async () => {
    setCards(answer());
    let release: (value: unknown) => void = () => {};
    open(context(server([new Promise((resolve) => { release = resolve; })]).request).ctx, { focus: "vault" });
    await flush();
    switchOf("box").click();
    const docs = setupOf("vault").querySelector<HTMLButtonElement>(".ae-card-docs")!;
    docs.focus();
    release(ok(withCards({ box: { on: false } }, 5)));
    await flush();
    expect(switchOf("box").getAttribute("aria-checked")).toBe("false");
    expect(document.activeElement).toBe(docs);
  });

  it("shows what is saved now on a 409 and says so in the row", async () => {
    setCards(answer());
    open(context(server([conflict(withCards({ deploys: { on: false } }, 9))]).request).ctx);
    await flush();
    switchOf("vault").click();
    await flush();
    expect(getCards()!.revision).toBe(9);
    expect(switchOf("deploys").getAttribute("aria-checked")).toBe("false");
    expect(messageOf("vault").hidden).toBe(false);
    expect(messageOf("vault").textContent).toBe("This changed elsewhere, so nothing was switched. Name vault is on; the list shows what is saved now.");
    expect(offLine()).toBe("");
  });

  it("takes the words about a switch away once a read says otherwise, and when the tab is left", async () => {
    setCards(answer());
    const refused = { ok: false, status: 403, body: { error: { code: "x", message: "Sign in again." } } };
    const panel = open(context(server([conflict(answer({ revision: 9 })), refused]).request).ctx);
    await flush();
    switchOf("vault").click();
    await flush();
    expect(messageOf("vault").textContent).toContain("Name vault is on;");
    // The same state read again: the words still fit.
    setCards(withCards({ box: { on: false } }, 10));
    expect(messageOf("vault").hidden).toBe(false);
    setCards(withCards({ vault: { on: false } }, 11));
    expect(messageOf("vault").hidden).toBe(true);
    switchOf("box").click();
    await flush();
    expect(messageOf("box").textContent).toBe("Sign in again.");
    panel.leave();
    expect(messageOf("box").hidden).toBe(true);
  });

  it("shows the browser-only gate's FastAPI detail text in the row, not a bare status", async () => {
    setCards(answer());
    open(context(server([{ ok: false, status: 403, body: { detail: "Use the Admin Center page." } }]).request).ctx);
    await flush();
    switchOf("vault").click();
    await flush();
    expect(messageOf("vault").textContent).toBe("Use the Admin Center page.");
    expect(getCards()!.revision).toBe(4);
  });

  it("asks the server what it holds after an answer that never came", async () => {
    setCards(answer());
    let held = answer();
    const { request } = server([new Error("Connection lost."), new AeRequestError(500, { error: { code: "x", message: "Could not save." } })], () => ok(held));
    open(context(request).ctx);
    await flush();
    // It landed after all.
    held = withCards({ vault: { on: false } }, 5);
    switchOf("vault").click();
    await flush();
    expect(offLine()).toContain("Name vault is off for everyone.");
    // It did not.
    switchOf("box").click();
    await flush();
    expect(messageOf("box").textContent).toBe("Could not save. Name box is still on.");
  });

  it("says it is not known when that cannot be read either", async () => {
    setCards(answer());
    let down = false;
    open(context(server([new Error("Connection lost.")], () => {
      if (down) throw new Error("Connection lost.");
      return ok(answer());
    }).request).ctx);
    await flush();
    down = true;
    switchOf("vault").click();
    await flush();
    expect(messageOf("vault").textContent).toBe("It is not known whether Name vault is on or off now: Connection lost. The page checks again by itself.");
    expect(tags("vault")).toEqual(["Not known"]);
    expect(rowOf("vault").hasAttribute("data-unknown")).toBe(true);
    expect(document.querySelectorAll(".cs-count")[2]!.textContent).toBe("0 of 1 on, 1 not known");
  });
});

describe("Undo", () => {
  async function turnedOff(...more: unknown[]) {
    setCards(answer());
    const made = server([ok(withCards({ vault: { on: false } }, 5)), ...more]);
    const panel = open(context(made.request).ctx);
    await flush();
    switchOf("vault").click();
    await flush();
    return { ...made, panel };
  }

  it("turns the card on again with the revision held at that time, and hands the focus to its switch", async () => {
    const { posts } = await turnedOff(ok(answer({ revision: 8 })));
    // Another change came in between.
    setCards(withCards({ vault: { on: false }, deploys: { on: false } }, 7));
    expect(offLine()).toContain("Name vault is off for everyone.");
    undo().focus();
    undo().click();
    undo().click();
    await flush();
    expect(posts).toEqual([{ id: "vault", on: false, revision: 4 }, { id: "vault", on: true, revision: 7 }]);
    expect(switchOf("vault").getAttribute("aria-checked")).toBe("true");
    expect(offLine()).toBe("");
    expect(document.activeElement).toBe(switchOf("vault"));
  });

  it("on a 409 shows what is saved now, says so and stays while the card is still off", async () => {
    const { posts } = await turnedOff(conflict(withCards({ vault: { on: false }, box: { on: false } }, 9)), ok(answer({ revision: 10 })));
    undo().click();
    await flush();
    expect(switchOf("box").getAttribute("aria-checked")).toBe("false");
    expect(offLine()).toContain("Name vault is still off.");
    expect(offLine()).toContain("shows what is saved now");
    undo().click();
    await flush();
    expect(posts.at(-1)).toEqual({ id: "vault", on: true, revision: 9 });
    expect(offLine()).toBe("");
  });

  it("on a 409 where somebody turned it on already, says that in the row", async () => {
    await turnedOff(conflict(answer({ revision: 9 })));
    undo().click();
    await flush();
    expect(offLine()).toBe("");
    expect(messageOf("vault").textContent).toContain("Name vault is on already");
  });

  it("says why it failed and can be pressed again", async () => {
    await turnedOff({ ok: false, status: 403, body: { error: { code: "refused", message: "Sign in again." } } });
    undo().click();
    await flush();
    expect(offLine()).toBe("Name vault was not turned on again. Sign in again.");
    expect(undo().hidden).toBe(false);
  });

  it("goes when a later read says the card is on, with the focus to its switch", async () => {
    await turnedOff();
    undo().focus();
    setCards(answer({ revision: 9 }));
    expect(offLine()).toBe("");
    expect(undo().hidden).toBe(true);
    expect(document.activeElement).toBe(switchOf("vault"));
  });

  it("does not appear when the answer comes after a newer one that says the card is on", async () => {
    setCards(answer());
    let release: (value: unknown) => void = () => {};
    open(context(server([new Promise((resolve) => { release = resolve; })]).request).ctx);
    await flush();
    switchOf("vault").click();
    setCards(answer({ revision: 9 }));
    release(ok(withCards({ vault: { on: false } }, 5)));
    await flush();
    expect(offLine()).toBe("");
    expect(messageOf("vault").textContent).toBe("This changed elsewhere meanwhile: Name vault is on.");
  });

  it("says once that the state is not known when neither Undo nor its check was answered, until a read says it", async () => {
    setCards(answer());
    let down = false;
    let held = withCards({ vault: { on: false } }, 5);
    const made = server([ok(held), new Error("Connection lost."), new Error("Connection lost.")], () => {
      if (down) throw new Error("Connection lost.");
      return ok(held);
    });
    const panel = open(context(made.request).ctx);
    await flush();
    setCards(answer({ revision: 5 }));
    switchOf("vault").click();
    await flush();
    down = true;
    undo().click();
    await flush();
    expect(document.querySelector(".cs-off .icon-circle-check")).toBeNull();
    expect(rowOf("vault").textContent).toContain("Not known whether it is on or off");
    expect(rowOf("vault").textContent).not.toContain("Turned off by");
    expect(offLine()).toBe("It is not known whether Name vault is on or off now: Connection lost. The page checks again by itself.");
    expect(messageOf("vault").hidden).toBe(true);
    expect(tags("vault")).toEqual(["Not known"]);
    expect(switchOf("vault").title).toContain("Not known whether");
    // Still off: the plain line is back, with its Undo.
    down = false;
    panel.enter();
    await flush();
    expect(tags("vault")).toEqual([]);
    expect(offLine()).toContain("Name vault is off for everyone.");
    down = true;
    undo().click();
    await flush();
    expect(tags("vault")).toEqual(["Not known"]);
    // It landed after all.
    down = false;
    held = answer({ revision: 6 });
    panel.enter();
    await flush();
    expect([offLine(), tags("vault").length, messageOf("vault").hidden]).toEqual(["", 0, true]);
  });

  it("goes when the tab is left, and a switch that answers after that draws no line", async () => {
    let release: (value: unknown) => void = () => {};
    const { panel } = await turnedOff(new Promise((resolve) => { release = resolve; }));
    panel.leave();
    expect(offLine()).toBe("");
    switchOf("box").click();
    panel.leave();
    release(ok(withCards({ vault: { on: false }, box: { on: false } }, 6)));
    await flush();
    expect(switchOf("box").getAttribute("aria-checked")).toBe("false");
    expect(offLine()).toBe("");
  });
});

describe("a state that is not known", () => {
  /** jsdom draws a frame of its own after a focus change (a timer too): let it pass before counting timers. */
  const FRAME = 20;
  /** A panel whose reads and writes fail while down() says so; the vault card's switch is pressed and lost. */
  async function lost() {
    let down = false;
    let held = answer();
    const made = server([new Error("Connection lost.")], () => {
      if (down) throw new Error("Connection lost.");
      return ok(held);
    });
    setCards(answer());
    const panel = open(context(made.request).ctx);
    await vi.advanceTimersByTimeAsync(0);
    down = true;
    switchOf("vault").click();
    await vi.advanceTimersByTimeAsync(FRAME);
    const reads = () => made.request.mock.calls.filter(([c]) => c.method === "GET").length;
    return { panel, reads, back: (next: CardsAnswer) => { down = false; held = next; }, request: made.request };
  }
  beforeEach(() => vi.useFakeTimers());
  afterEach(() => vi.useRealTimers());

  it("reads again by itself after 5, 15, 30 and 60 seconds, then each minute, with one timer, until it is known", async () => {
    expect(CHECK_AFTER_MS).toEqual([5_000, 15_000, 30_000, 60_000]);
    const { reads, back } = await lost();
    expect(messageOf("vault").textContent).toContain("The page checks again by itself.");
    expect(vi.getTimerCount()).toBe(1);
    let before = reads();
    for (const wait of [...CHECK_AFTER_MS, 60_000]) {
      await vi.advanceTimersByTimeAsync(wait - FRAME - 1);
      expect(reads()).toBe(before);
      await vi.advanceTimersByTimeAsync(1);
      expect(reads()).toBe((before += 1));
      await vi.advanceTimersByTimeAsync(FRAME);
      expect([reads(), vi.getTimerCount()]).toEqual([before, 1]);
    }
    back(withCards({ vault: { on: false } }, 5));
    await vi.advanceTimersByTimeAsync(60_000);
    await vi.advanceTimersByTimeAsync(FRAME);
    expect([tags("vault"), switchOf("vault").getAttribute("aria-checked"), vi.getTimerCount()]).toEqual([[], "false", 0]);
  });

  it("stops when the tab is left, goes on when it is back, and stops with the page", async () => {
    const { panel, reads } = await lost();
    panel.leave();
    // A tile that draws the page again starts nothing.
    setTile({ id: "vault", value: "3", note: "", health: "ok" });
    await vi.advanceTimersByTimeAsync(FRAME);
    expect([vi.getTimerCount(), tags("vault")]).toEqual([0, ["Not known"]]);
    const before = reads();
    panel.enter();
    await vi.advanceTimersByTimeAsync(5_000);
    expect(reads()).toBe(before + 2);
    panel.close();
    await vi.advanceTimersByTimeAsync(FRAME);
    expect(vi.getTimerCount()).toBe(0);
  });

  it("is in the switch's name, and stays after a press the server refuses, because nothing was read", async () => {
    const { request, back } = await lost();
    const name = () => switchOf("vault").getAttribute("aria-label");
    expect(name()).toBe("Name vault for everyone, not known whether on or off");
    request.mockResolvedValueOnce({ ok: false, status: 403, body: { error: { code: "x", message: "Sign in again." } } } as never);
    switchOf("vault").click();
    await vi.advanceTimersByTimeAsync(0);
    expect(tags("vault")).toEqual(["Not known"]);
    expect(messageOf("vault").textContent).toBe("Sign in again. It is not known whether Name vault is on or off now. The page checks again by itself.");
    back(answer({ revision: 5 }));
    await vi.advanceTimersByTimeAsync(CHECK_AFTER_MS[0]!);
    expect([tags("vault"), messageOf("vault").hidden, name()]).toEqual([[], true, "Name vault for everyone"]);
  });

  it("stays after an Undo the server refuses too", async () => {
    setCards(answer());
    let down = false;
    const made = server([ok(withCards({ vault: { on: false } }, 5)), new Error("Connection lost."), { ok: false, status: 403, body: { error: { code: "x", message: "Sign in again." } } }], () => {
      if (down) throw new Error("Connection lost.");
      return ok(answer());
    });
    open(context(made.request).ctx);
    await vi.advanceTimersByTimeAsync(0);
    switchOf("vault").click();
    await vi.advanceTimersByTimeAsync(0);
    down = true;
    for (const _ of [1, 2]) {
      undo().click();
      await vi.advanceTimersByTimeAsync(0);
      expect(tags("vault")).toEqual(["Not known"]);
    }
    expect(offLine()).toBe("It is not known whether Name vault is on or off now. The page checks again by itself. Sign in again.");
  });
});

describe("the line on top and the rows under it", () => {
  /**
   * jsdom has no layout: the line is 70 px high while it shows, the note 40; the rows start 100 px down, 50 px each,
   * and a row with a message is 30 px higher.
   */
  function layout(scrolled: number, wraps: (row: HTMLElement) => boolean = () => false) {
    const at = { scrolled };
    const line = () => (document.querySelector(".cs-off[data-on]") ? 70 : 0);
    const lines = () => line() + (note().hidden ? 0 : 40);
    const high = (row: Element) => (row.querySelector<HTMLElement>(".cs-row-msg")!.hidden && !wraps(row as HTMLElement) ? 50 : 80);
    vi.spyOn(window, "scrollY", "get").mockImplementation(() => at.scrolled);
    vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockImplementation(function (this: HTMLElement) {
      const box = (top: number, height: number) => ({ top, bottom: top + height, height, left: 0, right: 0, width: 0, x: 0, y: top, toJSON: () => ({}) });
      if (this.matches(".cs-off")) return box(0, line());
      const order = [...document.querySelectorAll(".cs-row")];
      const index = Math.max(0, order.indexOf(this.closest(".cs-row")!));
      const above = order.slice(0, index).reduce((sum, row) => sum + high(row), 0);
      return box(100 + lines() + above - at.scrolled, 50);
    });
    const by = vi.spyOn(window, "scrollBy").mockImplementation(((_x: number, y: number) => void (at.scrolled += y)) as never);
    const top = (id: string) => rowOf(id).getBoundingClientRect().top;
    return { at, by, top };
  }
  afterEach(() => vi.restoreAllMocks());

  it("keeps the pressed row where it is on the screen when the line comes and when it goes", async () => {
    setCards(answer());
    open(context(server([ok(withCards({ accounts: { on: false } }, 5)), ok(withCards({ accounts: { on: false }, box: { on: false } }, 6)), ok(withCards({ accounts: { on: false } }, 7))]).request).ctx);
    await flush();
    const { at, top } = layout(0);
    const before = top("accounts");
    switchOf("accounts").click();
    await flush();
    expect([offLine()!.length > 0, top("accounts"), at.scrolled]).toEqual([true, before, 70]);
    // Another press: the old line goes and a new one comes, and Undo takes it away.
    const next = top("box");
    switchOf("box").click();
    expect([offLine(), top("box")]).toEqual(["", next]);
    await flush();
    expect(top("box")).toBe(next);
    undo().click();
    await flush();
    expect([offLine(), top("box"), at.scrolled]).toEqual(["", next, 0]);
  });

  it("keeps the first row in sight in its place when a message above it goes, and the control with the focus", async () => {
    setCards(answer());
    const refusal = { ok: false, status: 403, body: { error: { code: "x", message: "Sign in again." } } };
    open(context(server([refusal, refusal]).request).ctx);
    await flush();
    const { at, top } = layout(110);
    switchOf("deploys").click();
    await flush();
    expect([messageOf("deploys").hidden, at.scrolled]).toEqual([false, 110]);
    // The reader has gone on: the row with the message is above the view, "git" is the first one in it.
    at.scrolled = 170;
    (document.activeElement as HTMLElement).blur();
    const before = top("git");
    expect(before).toBeGreaterThan(0);
    setCards(withCards({ deploys: { on: false } }, 5));
    expect([messageOf("deploys").hidden, top("git"), at.scrolled]).toEqual([true, before, 140]);
    // With the row of the message in sight too, the row with the focus is the one that is looked at.
    at.scrolled = 90;
    switchOf("deploys").click();
    await flush();
    headOf("box").focus();
    const focused = top("box");
    setCards(withCards({}, 6));
    expect([messageOf("deploys").hidden, top("box"), at.scrolled]).toEqual([true, focused, 60]);
  });

  it("does not hold a focused control that lies wholly under the line on top", async () => {
    setCards(answer());
    open(context(server([ok(withCards({ accounts: { on: false } }, 5))]).request).ctx);
    await flush();
    // "git" takes a second line while it is off.
    const { at, top } = layout(0, (row) => row.dataset.card === "git" && switchOf("git").getAttribute("aria-checked") === "false");
    switchOf("accounts").click();
    await flush();
    headOf("deploys").focus();
    await flush();
    // "deploys" ends under the line, "git" starts there, "box" is the first one in sight.
    at.scrolled = 155;
    const before = top("box");
    expect([top("deploys") + 50 <= 70, top("git") < 70, before >= 70]).toEqual([true, true, true]);
    setCards(withCards({ accounts: { on: false }, git: { on: true } }, 6));
    expect([top("box"), at.scrolled]).toEqual([before, 125]);
  });

  it("stays at its very top when a note comes, holds the rows further down, and leaves the scroll alone when it is left", async () => {
    setCards(answer());
    let down = false;
    const made = server([ok(withCards({ accounts: { on: false } }, 5))], () => {
      if (down) throw new Error("Connection lost.");
      return ok(getCards()!);
    });
    const panel = open(context(made.request).ctx);
    await flush();
    const { at, by, top } = layout(0);
    const again = async (fails: boolean) => {
      down = fails;
      panel.enter();
      await flush();
    };
    await again(true);
    expect([note().hidden, at.scrolled]).toEqual([false, 0]);
    await again(false);
    at.scrolled = 120;
    const before = top("box");
    await again(true);
    expect([note().hidden, top("box"), at.scrolled]).toEqual([false, before, 160]);
    await again(false);
    expect([note().hidden, top("box"), at.scrolled]).toEqual([true, before, 120]);
    switchOf("accounts").click();
    await flush();
    expect(at.scrolled).toBe(190);
    by.mockClear();
    panel.leave();
    expect([offLine(), at.scrolled, by.mock.calls.length]).toEqual(["", 190, 0]);
  });

  it("moves the page for a focus from the keyboard only, not for a press on a text box", async () => {
    setCards(answer());
    open(context(server([ok(withCards({ deploys: { on: false } }, 5))]).request).ctx);
    await flush();
    const { at, top } = layout(0);
    switchOf("deploys").click();
    await flush();
    at.scrolled = 200;
    // jsdom, like a browser, matches ":focus-visible" for more than the keyboard's focus.
    headOf("git").dispatchEvent(new Event("pointerdown", { bubbles: true }));
    headOf("git").focus();
    await flush();
    expect(at.scrolled).toBe(200);
    headOf("git").blur();
    key(document.body, "Tab");
    headOf("git").focus();
    await flush();
    expect(top("git")).toBeGreaterThanOrEqual(70);
  });

  it("does not cover the row that was pressed or the one that has the focus", async () => {
    setCards(answer());
    open(context(server([ok(withCards({ deploys: { on: false } }, 5))]).request).ctx);
    await flush();
    // The first row stands at the very top of the view.
    const { at, top } = layout(100);
    switchOf("deploys").click();
    await flush();
    expect(top("deploys")).toBeGreaterThanOrEqual(70);
    at.scrolled = 200;
    expect(top("git")).toBeLessThan(70);
    headOf("git").focus();
    await flush();
    expect(top("git")).toBeGreaterThanOrEqual(70);
  });
});

describe("reading the cards", () => {
  it("reads again on open and when the tab shows again, while the held rows stay", async () => {
    setCards(answer());
    let held = withCards({ deploys: { on: false } }, 8);
    const { request } = server([], () => ok(held));
    const panel = open(context(request).ctx);
    expect(switchOf("deploys").getAttribute("aria-checked")).toBe("true");
    await flush();
    expect(request).toHaveBeenCalledWith({ method: "GET", path: "/v1/ae/cards", body: undefined });
    expect(switchOf("deploys").getAttribute("aria-checked")).toBe("false");
    held = answer({ revision: 9 });
    panel.enter();
    await flush();
    expect(switchOf("deploys").getAttribute("aria-checked")).toBe("true");
  });

  it("says since when the list is old when a read fails, takes the green away, and recovers", async () => {
    setCards(answer());
    let down = true;
    const panel = open(context(server([], () => {
      if (down) throw new Error("The server is away");
      return ok(answer());
    }).request).ctx);
    await flush();
    expect(note().textContent).toMatch(/^Could not refresh the cards: The server is away\. The list shows what was saved at .*\d\d.*\.$/);
    expect(document.querySelector(".ae-cards-page")!.hasAttribute("data-stale")).toBe(true);
    expect(rowOf("vault")).not.toBeNull();
    down = false;
    panel.enter();
    await flush();
    expect(note().hidden).toBe(true);
    expect(document.querySelector(".ae-cards-page")!.hasAttribute("data-stale")).toBe(false);
  });

  it("lets the newest request decide: a slow failure says nothing, and a good switch clears an older failure", async () => {
    setCards(answer());
    const waiting: Array<{ resolve: (value: unknown) => void; reject: (error: Error) => void }> = [];
    const made = server([ok(withCards({ box: { on: false } }, 5))], () => new Promise((resolve, reject) => waiting.push({ resolve, reject })));
    const panel = open(context(made.request).ctx);
    panel.enter();
    expect(waiting).toHaveLength(2);
    waiting[1]!.resolve(ok(answer()));
    await flush();
    waiting[0]!.reject(new Error("The server is away"));
    await flush();
    expect(note().hidden).toBe(true);
    panel.enter();
    waiting[2]!.reject(new Error("The server is away"));
    await flush();
    expect(note().hidden).toBe(false);
    switchOf("box").click();
    await flush();
    expect(note().hidden).toBe(true);
    expect(document.querySelector(".ae-cards-page")!.hasAttribute("data-stale")).toBe(false);
  });

  it("freezes the page when a restarted server cannot read its card file, though its revision is lower", async () => {
    setCards(answer());
    const panel = open(context(server([], () => ok(answer({ revision: 0, state_ok: false }))).request).ctx);
    panel.enter();
    await flush();
    expect(note().textContent).toBe(FROZEN);
    expect(switchOf("vault").disabled).toBe(true);
  });

  it("disables every switch with its reason when the state file is unreadable, and moves the focus off it", () => {
    setCards(answer());
    open(context(server([], () => new Promise(() => {})).request).ctx);
    switchOf("vault").focus();
    setCards(answer({ state_ok: false }));
    for (const toggle of document.querySelectorAll<HTMLButtonElement>(".ae-card-switch")) {
      expect(toggle.disabled).toBe(true);
      expect(toggle.title).toContain("cannot be read");
    }
    expect(note().textContent).toBe(FROZEN);
    expect(document.activeElement).toBe(headOf("vault"));
  });

  it("reads the cards itself when none are held, and says so for a non-admin", async () => {
    open(context(server().request).ctx);
    expect(document.body.textContent).toContain("Reading the cards...");
    await flush();
    expect(rowOf("vault")).not.toBeNull();
    for (const panel of opened.splice(0)) panel.close();
    resetCardState();
    document.body.replaceChildren();
    open(context(server([], () => ({ ok: false, status: 403, body: { error: { code: "admin_only", message: "no" } } })).request).ctx);
    await flush();
    expect(document.body.textContent).toContain("Only an OmniGent admin");
    expect(document.querySelector("[data-card]")).toBeNull();
  });
});
