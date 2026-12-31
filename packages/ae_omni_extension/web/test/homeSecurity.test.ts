// The Home security card (2026-11-08): the folded line for every state, the hint, the links, the
// board's footer when it is off, the poller and a failed read.
import type { ExtensionContext } from "@omnigent/extension-sdk";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ADMIN_RECHECK_MS, AeRequestError, type HomeSecurityStatus } from "../src/api";
import { getFilter, resetAttention, setAttention } from "../src/attentionStore";
import { bandState, cardNotSetUp, doingText } from "../src/board";
import { HINT_MAX } from "../src/hint";
import {
  activateHomeSecurity,
  agoText,
  deactivateHomeSecurity,
  fillHomeButton,
  firewallShort,
  firewallText,
  homeButton,
  homeButtonView,
  homeSecurityState,
  homeSecuritySection,
  homeSecurityTile,
  POLL_MS,
  safeLink,
  safePortal,
  pathOf,
  renderHomeSecurity,
  scanText,
  SETTINGS_HINT,
  stateOf,
  stateWords,
  tileText,
  toneOf,
} from "../src/homeSecurity";
import { getTile, resetTiles, setTile } from "../src/tiles";
import { item, overview } from "./attentionFixtures";

const sdk = vi.hoisted(() => ({ defineExtension: vi.fn() }));
vi.mock("@omnigent/extension-sdk", () => sdk);

const status = (extra: Partial<HomeSecurityStatus> = {}): HomeSecurityStatus => ({
  reachable: true,
  stale: false,
  lastScan: "2026-11-08T09:00:00Z",
  alerts: 0,
  firewalla: { api: "up", boxOnline: true, checkedAt: "2026-11-08T10:00:00Z" },
  portalUrl: "https://fw.firewalla.net/box/abc",
  link: "https://home.example.com/security",
  readAt: "2026-11-08T10:00:05Z",
  ...extra,
});

describe("the folded line", () => {
  it("says the short text for each state, worst first", () => {
    expect(tileText(status())).toBe("Home OK");
    expect(tileText(status({ alerts: 1 }))).toBe("Home: 1 alert");
    expect(tileText(status({ alerts: 2 }))).toBe("Home: 2 alerts");
    expect(tileText(status({ firewalla: { api: "down", boxOnline: null, checkedAt: null } }))).toBe("Firewalla down");
    expect(tileText(status({ firewalla: { api: "up", boxOnline: false, checkedAt: null } }))).toBe("Firewalla down");
    expect(tileText(status({ stale: true }))).toBe("Home: scan stale");
    // Alerts outrank a stale scan, and say the scan is old.
    expect(tileText(status({ alerts: 3, stale: true }))).toBe("Home: 3 alerts (old scan)");
    expect(stateOf(status({ alerts: 3, stale: true }))).toBe("alerts");
    // The Services row says it once.
    const row = (alerts: number) => (setTile(homeSecurityTile(status({ alerts, stale: true }), null)), doingText("home-security"));
    expect([row(0), row(3)]).toEqual(["Home: scan stale", "Home: 3 alerts (old scan)"]);
    // A stale summary never reads "Firewalla down": the row says old, the tile is not red.
    const down = { api: "down", boxOnline: false, checkedAt: null } as const;
    expect(tileText(status({ stale: true, firewalla: down }))).toBe("Home: scan stale");
    expect(homeSecurityTile(status({ stale: true, firewalla: down }), null).health).toBe("attention");
    expect(firewallText(status({ stale: true, firewalla: down }))).toBe("Cannot be reached (old)");
    expect(firewallText(status({ stale: true }))).toBe("Up, box online (old)");
    expect(tileText(status({ reachable: false, alerts: 4 }))).toBe("Home unreachable");
    // Firewalla down outranks alerts; an unreachable home app outranks the firewall.
    expect(stateOf(status({ alerts: 3, firewalla: { api: "down", boxOnline: null, checkedAt: null } }))).toBe("firewall");
    expect(stateOf(status({ reachable: false, firewalla: { api: "down", boxOnline: null, checkedAt: null } }))).toBe(
      "unreachable",
    );
  });

  it("is green only when all is well, and an absent firewall does not count against it", () => {
    expect(homeSecurityTile(status(), null).health).toBe("ok");
    expect(homeSecurityTile(status({ firewalla: null }), null).health).toBe("ok");
    expect(homeSecurityTile(status({ alerts: 2 }), null).health).toBe("attention");
    expect(homeSecurityTile(status({ reachable: false }), null).health).toBe("problem");
    expect(homeSecurityTile(status(), null).brief).toBe("Home OK");
    expect(homeSecurityTile(status(), null).health).toBe("ok");
    // A firewall nobody has seen online is no reason for green words.
    const unseen = status({ firewalla: { api: "up", boxOnline: null, checkedAt: null } });
    expect(homeSecurityTile(unseen, null)).toMatchObject({ brief: "Home: no alerts", health: "idle" });
  });

  it("is Not set up for an off card, Unknown for a failed read and Reading before one", () => {
    const off = new AeRequestError(403, { error: { code: "admin_only", message: "off" } });
    expect(homeSecurityTile(null, off)).toMatchObject({ value: "Not set up", notSetUp: true, health: "idle" });
    expect(homeSecurityTile(null, new Error("boom"))).toMatchObject({ value: "Unknown", health: "attention" });
    expect(homeSecurityTile(null, null).value).toBe("Reading...");
    expect(homeSecurityTile(null, new Error("boom")).notSetUp).toBeUndefined();
  });
});

describe("the words", () => {
  it("reads the firewall row", () => {
    expect(firewallText(status())).toBe("Up, box online");
    expect(firewallText(status({ firewalla: null }))).toBe("Not reported");
    expect(firewallText(status({ firewalla: { api: "down", boxOnline: null, checkedAt: null } }))).toBe(
      "Cannot be reached",
    );
    expect(firewallText(status({ firewalla: { api: "unknown", boxOnline: null, checkedAt: null } }))).toBe("Unknown");
  });

  it("ages a scan and tolerates a bad time", () => {
    const now = Date.parse("2026-11-08T12:00:00Z");
    expect(agoText("2026-11-08T11:59:30Z", now)).toBe("just now");
    expect(agoText("2026-11-08T11:15:00Z", now)).toBe("45 min ago");
    expect(agoText("2026-11-08T09:00:00Z", now)).toBe("3 h ago");
    expect(agoText("2026-11-04T12:00:00Z", now)).toBe("4 d ago");
    expect(agoText(null, now)).toBe("");
    expect(agoText("nonsense", now)).toBe("");
  });

  it("carries a settings hint that is plain and short", () => {
    expect(SETTINGS_HINT.length).toBeGreaterThan(0);
    expect(SETTINGS_HINT.length).toBeLessThanOrEqual(HINT_MAX);
  });
});

describe("links", () => {
  it("keeps a portal link only on firewalla.net or a subdomain, https, as the browser reads it", () => {
    expect(safePortal("https://fw.firewalla.net/box/abc")).toBe("https://fw.firewalla.net/box/abc");
    expect(safePortal("https://firewalla.net/")).toBe("https://firewalla.net/");
    expect(safePortal("http://fw.firewalla.net/")).toBeNull();
    expect(safePortal("https://notfirewalla.net/")).toBeNull();
    expect(safePortal("https://firewalla.net.evil.example.com/")).toBeNull();
    expect(safePortal("https://name" + "@fw.firewalla.net/")).toBeNull();
    expect(safePortal("javascript:alert(1)")).toBeNull();
    expect(safePortal(null)).toBeNull();
  });

  it("refuses the parser-confusion case a browser and the server read differently", () => {
    const confused = "https://evil.example\\sub.firewalla.net/x";
    // The browser reads the backslash as a slash, so the host is evil.example.
    expect(new URL(confused).hostname).toBe("evil.example");
    expect(safePortal(confused)).toBeNull();
    expect(safeLink(confused)).toBeNull();
    expect(safePortal("https://fw.firewalla.net/a b")).toBeNull();
  });

  it("keeps a security link only when it is http or https", () => {
    expect(safeLink("https://home.example.com/security")).toBe("https://home.example.com/security");
    expect(safeLink("http://192.0.2.10:8080/")).toBe("http://192.0.2.10:8080/");
    expect(safeLink("javascript:alert(1)")).toBeNull();
    expect(safeLink("ftp://home.example.com/")).toBeNull();
  });

  it("draws no link for a confused address even if the server sent it", () => {
    const body = document.createElement("div");
    renderHomeSecurity(body, null, status({ portalUrl: "https://evil.example\\sub.firewalla.net/x" }), null);
    expect([...body.querySelectorAll("a")].map((a) => a.textContent)).toEqual(["Security page"]);
  });
});

describe("the band", () => {
  const down = { api: "up", boxOnline: false, checkedAt: null } as const;
  const NOW = Date.parse("2026-11-08T12:00:00Z");
  const tones = (data: HomeSecurityStatus) => pathOf(data, null).map((node) => node.tone);
  const words = (data: HomeSecurityStatus, title: string | null = null) => pathOf(data, title).map((node) => `${node.name}: ${node.words}`);

  beforeEach(() => resetAttention());
  afterEach(() => resetAttention());

  it("says every state in words, with a tone", () => {
    const of = (extra: Partial<HomeSecurityStatus>) => {
      const { text, tone } = stateWords(status(extra), null);
      return [text, tone];
    };
    expect(of({})).toEqual(["All quiet", "ok"]);
    expect(of({ alerts: 1 })).toEqual(["1 alert", "warn"]);
    expect(of({ alerts: 2 })).toEqual(["2 alerts", "warn"]);
    expect(of({ stale: true })).toEqual(["Scan is late", "warn"]);
    expect(of({ firewalla: down, alerts: 2 })).toEqual(["Firewall is offline", "err"]);
    expect(of({ reachable: false })).toEqual(["No answer", "err"]);
    expect(stateWords(null, null)).toMatchObject({ text: "Reading...", tone: "idle" });
    expect(stateWords(null, new Error("x"))).toMatchObject({ text: "Could not be read", tone: "warn" });
  });

  it("draws the way in for each state", () => {
    expect(words(status())).toEqual(["Internet: outside", "Firewalla: Online", "Home: No alerts"]);
    expect(tones(status())).toEqual(["plain", "ok", "ok"]);
    expect(words(status({ alerts: 1 }), "New device")).toEqual(["Internet: outside", "Firewalla: Online", "1 alert: New device"]);
    expect(tones(status({ alerts: 1 }))).toEqual(["plain", "ok", "warn"]);
    // The firewall down is red, and the house still says what is open.
    expect(words(status({ firewalla: down, alerts: 2 }))).toEqual(["Internet: outside", "Firewalla: Offline", "2 alerts: "]);
    expect(tones(status({ firewalla: down, alerts: 2 }))).toEqual(["plain", "err", "warn"]);
    // A late scan says nothing current about the firewall, up or down.
    expect(words(status({ stale: true }))).toEqual(["Internet: outside", "Firewalla: Online (old)", "Home: Scan is late"]);
    expect(tones(status({ stale: true, firewalla: down }))).toEqual(["plain", "idle", "warn"]);
    expect(words(status({ reachable: false }))).toEqual(["Internet: No answer", "Firewalla: No answer", "Home: No answer"]);
    expect(tones(status({ reachable: false }))).toEqual(["idle", "idle", "idle"]);
    expect(words(status({ firewalla: null }))[1]).toBe("Firewalla: Not reported");
  });

  it("says when the last scan was, by date on another day", () => {
    expect(scanText(status(), NOW)).toMatch(/^Last scan \d{1,2}:\d\d.*, on time\.$/);
    expect(scanText(status({ lastScan: "2026-11-05T12:00:00Z", stale: true }), NOW)).toBe("Last scan Nov 5, late.");
    expect(scanText(status({ reachable: false }), NOW)).not.toContain("on time");
    expect(scanText(status({ lastScan: null }), NOW)).toBe("No scan yet.");
  });

  it("names the alert by its Needs you item and jumps to it", () => {
    setAttention(overview([item("h1", { source: "home", title: "New device" }), item("g1")]));
    const body = document.createElement("div");
    renderHomeSecurity(body, null, status({ alerts: 1 }), null, NOW);
    expect(body.querySelector(".hs-node:last-child .hs-words")?.textContent).toBe("New device");
    body.querySelector<HTMLButtonElement>(".hs-look")!.click();
    expect(getFilter()).toBe("home");
    renderHomeSecurity(body, null, status(), null, NOW);
    expect(body.querySelector(".hs-look")).toBeNull();
  });

  it("shows two links that open in a new tab", () => {
    const body = document.createElement("div");
    renderHomeSecurity(body, null, status(), null, NOW);
    const links = [...body.querySelectorAll<HTMLAnchorElement>("a.hs-link")];
    expect(links.map((a) => [a.textContent, a.href])).toEqual([
      ["Security page", "https://home.example.com/security"],
      ["Firewalla", "https://fw.firewalla.net/box/abc"],
    ]);
    for (const a of links) {
      expect(a.target).toBe("_blank");
      expect(a.rel).toContain("noopener");
    }
  });

  it("leaves out a link the server did not send", () => {
    const body = document.createElement("div");
    renderHomeSecurity(body, null, status({ link: null, portalUrl: null }), null);
    expect(body.querySelectorAll("a")).toHaveLength(0);
  });

  it("says so when the home app did not answer, with where its address is set, and when a read failed", () => {
    const body = document.createElement("div");
    renderHomeSecurity(body, null, status({ reachable: false }), null);
    expect(body.textContent).toContain("did not answer");
    expect(body.querySelector(".ae-hint-btn")).not.toBeNull();
    renderHomeSecurity(body, null, null, new Error("offline"));
    expect(body.textContent).toContain("Could not read home security");
  });

  it("leaves the page alone when a poll brings the same answer, and keeps the focus when it does not", () => {
    const body = document.createElement("div");
    const state = bandState();
    document.body.replaceChildren(state, body);
    renderHomeSecurity(body, state, status(), null, NOW);
    const [path, dot] = [body.querySelector(".hs-path"), state.firstChild];
    renderHomeSecurity(body, state, status({ readAt: status().readAt }), null, NOW);
    expect(body.querySelector(".hs-path")).toBe(path);
    expect(state.firstChild).toBe(dot);
    body.querySelector<HTMLAnchorElement>("a.hs-link")!.focus();
    renderHomeSecurity(body, state, status({ alerts: 1 }), null, NOW);
    expect(document.activeElement?.textContent).toBe("Security page");
    document.body.replaceChildren();
  });
});

describe("the poller", () => {
  const ctx = (request: ReturnType<typeof answer>) => ({ server: { request } }) as unknown as ExtensionContext;
  const answer = (body: unknown) =>
    vi.fn(async (_req: { method: string; path: string }) => ({ ok: true, status: 200, body }));

  beforeEach(() => {
    vi.useFakeTimers();
    resetTiles();
  });
  afterEach(() => {
    deactivateHomeSecurity();
    vi.useRealTimers();
  });

  it("reads every 60 s, skips a hidden tab and stops on deactivate", async () => {
    const request = answer(status());
    const root = document.createElement("div");
    root.append(homeSecuritySection(), bandState());
    activateHomeSecurity(ctx(request), root);
    await vi.advanceTimersByTimeAsync(0);
    expect(request).toHaveBeenCalledTimes(1);
    expect(request.mock.calls[0][0]).toMatchObject({ method: "GET", path: "/v1/ae/home-security" });
    expect(getTile("homesecurity")?.value).toBe("Home OK");

    await vi.advanceTimersByTimeAsync(POLL_MS);
    expect(request).toHaveBeenCalledTimes(2);

    const visibility = vi.spyOn(document, "visibilityState", "get").mockReturnValue("hidden");
    await vi.advanceTimersByTimeAsync(POLL_MS);
    expect(request).toHaveBeenCalledTimes(2);
    visibility.mockRestore();

    await vi.advanceTimersByTimeAsync(0);
    deactivateHomeSecurity();
    await vi.advanceTimersByTimeAsync(POLL_MS * 3);
    expect(request).toHaveBeenCalledTimes(2);
  });

  it("backs off to the admin recheck interval after an admin_only answer", async () => {
    const request = vi.fn(async (_req: { method: string; path: string }) => ({
      ok: false,
      status: 403,
      body: { error: { code: "admin_only", message: "no" } },
    }));
    const root = document.createElement("div");
    root.append(homeSecuritySection(), bandState());
    activateHomeSecurity(ctx(request), root);
    await vi.advanceTimersByTimeAsync(0);
    expect(request).toHaveBeenCalledTimes(1);
    await vi.advanceTimersByTimeAsync(POLL_MS * 3);
    expect(request).toHaveBeenCalledTimes(1);
    // A focus inside the window does not read again either.
    window.dispatchEvent(new Event("focus"));
    await vi.advanceTimersByTimeAsync(0);
    expect(request).toHaveBeenCalledTimes(1);
    await vi.advanceTimersByTimeAsync(ADMIN_RECHECK_MS);
    expect(request).toHaveBeenCalledTimes(2);
  });

  it("takes an off answer as Not set up and leaves the board", async () => {
    const request = answer({ off: true, card: "home-security" });
    const root = document.createElement("div");
    root.append(homeSecuritySection(), bandState());
    activateHomeSecurity(ctx(request), root);
    await vi.advanceTimersByTimeAsync(0);
    expect(getTile("homesecurity")?.notSetUp).toBe(true);
    expect(cardNotSetUp("home-security")).toBe(true);
  });
});

describe("the Overview's button (2026-12-10)", () => {
  const NOW = Date.parse("2026-11-08T22:00:00Z");
  const view = (data: HomeSecurityStatus | null, action: "investigate" | "chat" | "open" = "investigate", error: unknown = null) =>
    homeButtonView(data, error, action, NOW);
  const down = { api: "down", boxOnline: null, checkedAt: null } as const;

  it("says the folded line over the firewall and the scan's age, in the tone of each state", () => {
    expect(view(status({ alerts: 2 }))).toMatchObject({
      line: "Home: 2 alerts",
      sub: "Firewalla up · scan 13 h ago",
      tone: "warn",
      act: "investigate",
    });
    expect(view(status())).toMatchObject({ line: "Home OK", sub: "Firewalla up · scan 13 h ago", tone: "ok", act: "open" });
    expect(view(status({ firewalla: down }))).toMatchObject({ line: "Firewalla down", sub: "Firewalla down · scan 13 h ago", tone: "err" });
    expect(view(status({ stale: true }))).toMatchObject({ line: "Home: scan stale", sub: "Firewalla up (old) · scan 13 h ago", tone: "warn" });
    expect(view(status({ reachable: false }))).toMatchObject({ line: "Home unreachable", sub: "Home app not answering · scan 13 h ago", tone: "err" });
    expect(view(status({ alerts: 3, stale: true }))).toMatchObject({ line: "Home: 3 alerts (old scan)", tone: "warn", act: "investigate" });
    expect(view(status({ lastScan: null, firewalla: null }))!.sub).toBe("no scan yet");
  });

  it("reads Investigate only with open alerts, and opens the chat that holds them", () => {
    expect(view(status({ alerts: 0 }), "investigate")!.act).toBe("open");
    expect(view(status({ alerts: 2 }), "chat")!.act).toBe("chat");
    expect(view(status({ alerts: 2 }), "open")!.act).toBe("open");
    // Firewalla down with alerts open still investigates them: the worst state colours it, the alerts decide the action.
    expect(view(status({ alerts: 2, firewalla: down }))).toMatchObject({ tone: "err", act: "investigate" });
    expect(view(status({ alerts: 2 }))!.label).toBe(
      "Home: 2 alerts, Firewalla up · scan 13 h ago. Investigate: open one chat on every open home alert",
    );
    expect(view(status())!.label).toContain("Open the Home security card on the Box tab");
  });

  it("shows nothing before the first answer or for an admin-only answer, and a failed read in amber", () => {
    expect(view(null)).toBeNull();
    expect(view(null, "open", new AeRequestError(403, { error: { code: "admin_only", message: "off" } }))).toBeNull();
    expect(view(null, "investigate", new Error("boom"))).toMatchObject({ line: "Home security unknown", tone: "warn", act: "open" });
  });

  it("hides the button for an admin only answer even over an older good read (review round 1)", () => {
    const adminOnly = new AeRequestError(403, { error: { code: "admin_only", message: "off" } });
    expect(view(status({ alerts: 2 }), "investigate", adminOnly)).toBeNull();
  });

  it("marks a failed refresh over a cached answer as the last answer, never in the neutral tone (review round 1)", () => {
    const failed = view(status(), "open", new Error("offline"))!;
    expect(failed).toMatchObject({ line: "Home OK", sub: "Firewalla up · scan 13 h ago · last answer", tone: "warn" });
    expect(failed.label).toContain("last answer");
    // A worse state keeps its own tone.
    expect(view(status({ firewalla: down }), "open", new Error("offline"))!.tone).toBe("err");
    expect(view(status({ alerts: 2 }), "investigate", new Error("offline"))).toMatchObject({ tone: "warn", act: "investigate" });
  });

  it("names the firewall in a few words, and the tone of a state worst first", () => {
    expect(firewallShort(status({ firewalla: null }))).toBe("");
    expect(firewallShort(status({ firewalla: { api: "up", boxOnline: false, checkedAt: null } }))).toBe("Firewalla box offline");
    expect(firewallShort(status({ firewalla: { api: "unknown", boxOnline: null, checkedAt: null } }))).toBe("Firewalla state unknown");
    expect([toneOf("ok"), toneOf("alerts"), toneOf("stale"), toneOf("firewall"), toneOf("unreachable")]).toEqual(["ok", "warn", "warn", "err", "err"]);
  });

  it("writes the words into one button with a chevron, never an arrow", () => {
    const node = homeButton();
    expect(node.type).toBe("button");
    fillHomeButton(node, view(status({ alerts: 2 }))!);
    expect(node.querySelector(".hs-btn-line")!.textContent).toBe("Home: 2 alerts");
    expect(node.querySelector(".hs-btn-act-w")!.textContent).toBe("Investigate");
    expect(node.querySelector("svg.icon-chevron-right")).not.toBeNull();
    expect(node.querySelector("svg.icon-arrow-right")).toBeNull();
    expect(node.dataset).toMatchObject({ tone: "warn", act: "investigate" });
    expect(node.getAttribute("aria-label")).toBe(node.title);
    fillHomeButton(node, view(status())!);
    expect(node.querySelector(".hs-btn-act-w")!.textContent).toBe("");
    expect(node.dataset).toMatchObject({ tone: "ok", act: "open" });
  });

  it("records the card's newest answer for the button, and forgets it on deactivate", async () => {
    resetTiles();
    const request = vi.fn(async () => ({ ok: true, status: 200, body: status({ alerts: 2 }) }));
    const root = document.createElement("div");
    root.append(homeSecuritySection(), bandState());
    activateHomeSecurity({ server: { request } } as unknown as ExtensionContext, root);
    await vi.waitFor(() => expect(homeSecurityState().data?.alerts).toBe(2));
    deactivateHomeSecurity();
    expect(homeSecurityState().data).toBeNull();
  });
});
