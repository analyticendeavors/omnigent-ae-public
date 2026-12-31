// The Git entry of the Cards panel (2026-11-08, card setup part 3): company tokens per account,
// other admins' counts, "My GitHub accounts", the token input wipe, and the no-key text.
// Every call is mocked; names are example-org, octo-user and owner@example.com.
import type { ExtensionContext } from "@omnigent/extension-sdk";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { type CardsAnswer, resetCardState, setCards } from "../src/cardState";
import { type OpenCardsPanel, openCardsPanel } from "../src/cardsPanel";
import {
  APP_HINT,
  APP_ID_HINT,
  APP_KEY_HINT,
  APP_NOT_SET,
  APP_SAVE_NOTE,
  EXPIRY_WARN_DAYS,
  INSTALL_HINT,
  KEY_NAME,
  NO_KEY_TEXT,
  READS_APP,
  READS_APP_FAILED,
  READS_APP_PENDING,
  READS_SERVER,
  READS_SERVER_NO_APP,
  SOURCE_HINT,
  TOKEN_HINT,
  expirySoon,
} from "../src/gitSetup";
import type { CompanyApp, CompanyTokenOwner, MineAnswer, UsersAnswer } from "../src/gitSetupApi";
import { HINT_MAX } from "../src/hint";

const TOKEN = `github_pat_${"A1b2C3d4".repeat(6)}`;
const soon = new Date(Date.now() + 5 * 86_400_000).toISOString();
const later = new Date(Date.now() + 90 * 86_400_000).toISOString();

function cards(owners: CompanyTokenOwner[], app?: CompanyApp): CardsAnswer {
  return {
    revision: 3,
    state_ok: true,
    cards: [
      {
        id: "git",
        name: "Git repos",
        group: "ship",
        description: "Repos across your GitHub accounts",
        sources: ["git", "git-mine"],
        on: true,
        default_on: true,
        changed_by: null,
        changed_at: null,
        fields: [
          {
            label: "Token for one account",
            env: "AE_GIT_TOKEN_",
            kind: "secret",
            hint: "One token per GitHub account.",
            env_only: false,
            status: "set",
            owners,
            ...(app ? { app } : {}),
          } as CardsAnswer["cards"][number]["fields"][number],
        ],
      },
    ],
  };
}

const OWNERS: CompanyTokenOwner[] = [
  { owner: "example-org", env_name: "AE_GIT_TOKEN_EXAMPLE_ORG", source: "env" },
  {
    owner: "fabrikam-labs",
    env_name: "AE_GIT_TOKEN_FABRIKAM_LABS",
    source: "saved",
    saved_by: "owner@example.com",
    saved_at: "2026-11-07T10:00:00Z",
    github_login: "octo-user",
    expires_at: soon,
  },
  { owner: "contoso", env_name: "AE_GIT_TOKEN_CONTOSO", source: "missing" },
];

const MINE = (over: Partial<MineAnswer> = {}): MineAnswer => ({
  key_configured: true,
  revision: 7,
  accounts: [
    { account: "octo-user", github_login: "octo-user", saved_at: "2026-11-07T10:00:00Z", expires_at: later, repos: 6 },
  ],
  repos: [],
  ...over,
});
const USERS: UsersAnswer = { users: [{ login: "other@example.com", accounts: 1, repos: 1 }] };

interface Call {
  method: string;
  path: string;
  body?: unknown;
}
type Reply = { ok: boolean; status: number; body: unknown };
const ok = (body: unknown): Reply => ({ ok: true, status: 200, body });

function setup(routes: Record<string, Reply | ((call: Call) => Reply)>, owners = OWNERS) {
  const calls: Call[] = [];
  const base: Record<string, Reply | ((call: Call) => Reply)> = {
    "GET /v1/ae/cards": ok(cards(owners)),
    "GET /v1/ae/git/mine": ok(MINE()),
    "GET /v1/ae/git/users": ok(USERS),
    ...routes,
  };
  const request = vi.fn(async (call: Call) => {
    calls.push(call);
    const route = base[`${call.method} ${call.path}`];
    if (!route) return { ok: false, status: 500, body: { error: { code: "x", message: `unexpected ${call.method} ${call.path}` } } };
    return typeof route === "function" ? route(call) : route;
  });
  const set = vi.fn(async () => undefined);
  const openExternal = vi.fn(async () => undefined);
  const context = {
    server: { request },
    storage: { user: { get: vi.fn(async () => undefined), set } },
    navigation: { openExternal },
  } as unknown as ExtensionContext;
  return { context, calls, set, openExternal };
}

const opened: OpenCardsPanel[] = [];
async function open(context: ExtensionContext) {
  opened.push(openCardsPanel(context, { into: document.body, focus: "git" }));
  await flush();
}
const flush = async () => {
  for (let n = 0; n < 6; n += 1) await new Promise((resolve) => setTimeout(resolve, 0));
};
const root = () => document.querySelector<HTMLElement>("[data-git-setup]")!;
const byText = (label: string) =>
  [...root().querySelectorAll<HTMLButtonElement>("button")].find((b) => b.textContent === label)!;
const owner = (name: string) => root().querySelector<HTMLElement>(`[data-owner="${name}"]`)!;
const tokenInput = () => root().querySelector<HTMLInputElement>("input.ae-git-token")!;
function type(input: HTMLInputElement, value: string) {
  input.value = value;
  input.dispatchEvent(new Event("input", { bubbles: true }));
}

beforeEach(() => {
  resetCardState();
  document.body.replaceChildren();
});
afterEach(() => {
  for (const panel of opened.splice(0)) panel.close();
  document.body.replaceChildren();
});

describe("in the Change here half of Setup (2026-12-23)", () => {
  it("draws nothing when a read brings the same card, and keeps the focus on the same button when it changed", async () => {
    const { context } = setup({});
    await open(context);
    expect(document.querySelector(".cs-here")!.contains(root())).toBe(true);
    const add = byText("Add token");
    add.focus();
    setCards({ ...cards(OWNERS), revision: 8 });
    expect(byText("Add token")).toBe(add);
    // Another account's token was saved elsewhere: the rows are drawn again.
    setCards({ ...cards(OWNERS.map((o) => (o.owner === "fabrikam-labs" ? { ...o, github_login: "other-user" } : o))), revision: 9 });
    expect(byText("Add token")).not.toBe(add);
    expect(document.activeElement).toBe(byText("Add token"));
  });
});

describe("two accounts, one token box (2026-12-23)", () => {
  const SAVED_TWO: CompanyTokenOwner[] = [OWNERS[1]!, { ...OWNERS[1]!, owner: "northwind", env_name: "AE_GIT_TOKEN_NORTHWIND" }, OWNERS[2]!];
  const press = (name: string, label: string) => [...owner(name).querySelectorAll<HTMLButtonElement>("button")].find((b) => b.textContent === label)!;

  it("empties the box when another account's form opens, and keeps it for the same one", async () => {
    const { context, calls } = setup({ "POST /v1/ae/git/company/token": ok({}) }, SAVED_TWO);
    await open(context);
    press("contoso", "Add token").click();
    type(tokenInput(), TOKEN);
    press("contoso", "Add token").click();
    expect(tokenInput().value).toBe(TOKEN);
    press("fabrikam-labs", "Replace").click();
    expect(owner("fabrikam-labs").contains(tokenInput())).toBe(true);
    expect(tokenInput().value).toBe("");
    byText("Save token").click();
    await flush();
    expect(calls.some((c) => c.path === "/v1/ae/git/company/token")).toBe(false);
  });

  it("says over the box and in every button's name whose token it is, for the company and for my own", async () => {
    const { context } = setup({}, SAVED_TWO);
    await open(context);
    const label = (from = root()) => from.querySelector<HTMLLabelElement>("label.ae-git-token-label")!;
    const names = (from: HTMLElement) => [...from.querySelectorAll("button")].map((b) => b.getAttribute("aria-label") ?? b.textContent);
    press("contoso", "Add token").click();
    expect([label().textContent, label().htmlFor === tokenInput().id]).toEqual(["Token for contoso", true]);
    expect(names(owner("contoso"))).toEqual(["Add token for contoso", "Save token for contoso", "Cancel the token for contoso"]);
    expect(names(owner("northwind"))).toEqual(["Replace the token for northwind", "Clear the token for northwind"]);
    byText("Cancel").click();
    const mine = () => root().querySelector<HTMLElement>('[data-part="mine"]')!;
    const inMine = (words: string) => [...mine().querySelectorAll<HTMLButtonElement>("button")].find((b) => b.textContent === words)!;
    inMine("Replace").click();
    expect(label(mine()).textContent).toBe("Token for octo-user");
    expect(names(mine())).toEqual(["Replace the token for octo-user", "Remove octo-user", "Check the token for octo-user", "Cancel the token for octo-user"]);
    inMine("Cancel").click();
    inMine("Connect another account").click();
    expect(label(mine()).textContent).toBe("Token for a new account");
  });

  it("keeps the focus on the same account after a redraw, and on its row when the button is gone", async () => {
    const { context } = setup({}, SAVED_TWO);
    await open(context);
    press("northwind", "Replace").focus();
    // The account above lost its token, so the second Replace of the page is now the only one.
    const lost = SAVED_TWO.map((o) => (o.owner === "fabrikam-labs" ? { ...OWNERS[2]!, owner: o.owner } : o));
    setCards({ ...cards(lost), revision: 8 });
    expect(document.activeElement).toBe(press("northwind", "Replace"));
    const both = lost.map((o) => (o.owner === "northwind" ? { ...OWNERS[2]!, owner: o.owner } : { ...OWNERS[1]!, owner: o.owner }));
    setCards({ ...cards(both), revision: 9 });
    expect(document.activeElement).toBe(owner("northwind"));
  });

  it("leaves the focus on the account's row after Enter on its token, never in the App ID box", async () => {
    const { context } = setup({ "POST /v1/ae/git/company/token": ok({}) }, SAVED_TWO);
    await open(context);
    press("contoso", "Add token").click();
    type(tokenInput(), TOKEN);
    tokenInput().dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true, cancelable: true }));
    await flush();
    expect(document.activeElement).toBe(owner("contoso"));
  });

  it("puts name and buttons on one line and the words beneath", async () => {
    const { context } = setup({}, SAVED_TWO);
    await open(context);
    const line = owner("contoso").querySelector(".ae-git-acct")!;
    expect([...line.children].map((n) => n.className)).toEqual(["ae-git-who", "ae-git-acts", "ae-git-line"]);
    expect(line.querySelector(".ae-git-line button")).toBeNull();
  });
});

describe("reading the accounts (2026-12-23)", () => {
  it("tries a failed read again when the row opens and on Refresh, not at every redraw", async () => {
    let down = true;
    const { context, calls } = setup({
      "GET /v1/ae/git/mine": () => (down ? { ok: false, status: 503, body: { error: { code: "x", message: "Away." } } } : ok(MINE())),
    });
    await open(context);
    const reads = () => calls.filter((c) => c.path === "/v1/ae/git/mine").length;
    expect(reads()).toBe(1);
    expect(root().textContent).toContain("Away.");
    setCards({ ...cards(OWNERS), revision: 8 });
    setCards({ ...cards(OWNERS), revision: 9 });
    await flush();
    expect(reads()).toBe(1);
    opened[0]!.enter();
    await flush();
    expect(reads()).toBe(2);
    down = false;
    const head = document.querySelector<HTMLButtonElement>(".ae-card-row-head")!;
    head.click();
    head.click();
    await flush();
    expect(reads()).toBe(3);
    expect(root().querySelector('[data-account="octo-user"]')).not.toBeNull();
    head.click();
    head.click();
    await flush();
    expect(reads()).toBe(3);
  });

  it("turns an expiry amber when its day comes, though the answer is the same", async () => {
    vi.useFakeTimers({ toFake: ["Date"] });
    try {
      const edge = [{ ...OWNERS[1]!, expires_at: new Date(Date.now() + 15 * 86_400_000).toISOString() }];
      const { context } = setup({}, edge);
      await open(context);
      const tone = () => owner("fabrikam-labs").querySelector<HTMLElement>(".ae-git-expiry")!.dataset.tone;
      expect(tone()).toBe("ok");
      vi.setSystemTime(Date.now() + 2 * 86_400_000);
      setCards({ ...cards(edge) });
      expect(tone()).toBe("warn");
    } finally {
      vi.useRealTimers();
    }
  });

  it("says where it can be seen that a token was saved when no field can be typed", async () => {
    const { context } = setup({ "POST /v1/ae/git/company/token": ok({}) });
    await open(context);
    byText("Add token").click();
    type(tokenInput(), TOKEN);
    byText("Save token").click();
    await flush();
    const said = [...document.querySelectorAll<HTMLElement>(".cs-save-note")].find((n) => n.textContent === "Saved the token for contoso.")!;
    expect(said.closest("[hidden]")).toBeNull();
    expect(document.querySelector<HTMLElement>(".ae-card-save")!.hidden).toBe(true);
  });
});

describe("a card flip elsewhere in the list (2026-12-10)", () => {
  it("leaves the focus in the Git token field while another card's switch flip returns", async () => {
    let release: () => void = () => {};
    const gate = new Promise<void>((resolve) => { release = resolve; });
    const withDeploys = (on: boolean): CardsAnswer => {
      const answer = cards(OWNERS);
      answer.cards.push({ ...answer.cards[0]!, id: "deploys", name: "Deploys", sources: [], fields: [], on });
      return answer;
    };
    const { context } = setup({
      "GET /v1/ae/cards": ok(withDeploys(true)),
      "POST /v1/ae/cards/state": () => ok({ ...withDeploys(false), revision: 4 }),
    });
    const request = (context.server as unknown as { request: ReturnType<typeof vi.fn> }).request;
    const plain = request.getMockImplementation() as (call: Call) => Promise<Reply>;
    request.mockImplementation(async (call: Call) => {
      if (call.method === "POST" && call.path === "/v1/ae/cards/state") await gate;
      return plain(call);
    });
    await open(context);
    byText("Add token").click();
    document.querySelector<HTMLButtonElement>('[data-card="deploys"] .ae-card-switch')!.click();
    const input = tokenInput();
    input.focus();
    expect(document.activeElement).toBe(input);
    release();
    await flush();
    expect(document.querySelector('[data-card="deploys"] .ae-card-switch')!.getAttribute("aria-checked")).toBe("false");
    expect(document.activeElement).toBe(tokenInput());
    expect(tokenInput().isConnected).toBe(true);
  });
});

describe("company tokens", () => {
  it("lists each owner: environment (read only), saved (Replace, Clear) and not set (Add token)", async () => {
    const { context } = setup({});
    await open(context);
    expect(owner("example-org").textContent).toContain("Token from the server's environment, AE_GIT_TOKEN_EXAMPLE_ORG");
    expect(owner("example-org").querySelector("button")).toBeNull();
    const saved = owner("fabrikam-labs");
    expect(saved.textContent).toContain("Saved by owner@example.com on");
    expect(saved.textContent).toContain("expires");
    expect([...saved.querySelectorAll("button")].map((b) => b.textContent)).toEqual(["Replace", "Clear"]);
    expect(saved.querySelector('.ae-git-expiry[data-tone="warn"]')).not.toBeNull();
    expect(owner("contoso").textContent).toContain("Not set");
    expect([...owner("contoso").querySelectorAll("button")].map((b) => b.textContent)).toEqual(["Add token"]);
  });

  it("warns on an expiry within 14 days, and not beyond", () => {
    expect(EXPIRY_WARN_DAYS).toBe(14);
    expect(expirySoon(soon)).toBe(true);
    expect(expirySoon(later)).toBe(false);
    expect(expirySoon(null)).toBe(false);
  });

  it("adds a token in a password input, posts it, and wipes the input even when the answer is an error", async () => {
    const { context, calls, set } = setup({
      "POST /v1/ae/git/company/token": () => ({
        ok: false,
        status: 422,
        // A server that echoed the token back must not get it onto the screen.
        body: { error: { code: "x", message: `GitHub refused ${TOKEN}` } },
      }),
    });
    await open(context);
    byText("Add token").click();
    const input = tokenInput();
    expect(input.type).toBe("password");
    expect(input.getAttribute("autocomplete")).toBe("off");
    expect(input.getAttribute("spellcheck")).toBe("false");
    type(input, TOKEN);
    byText("Save token").click();
    await flush();
    const post = calls.find((c) => c.path === "/v1/ae/git/company/token")!;
    expect(post.method).toBe("POST");
    expect(post.body).toEqual({ owner: "contoso", token: TOKEN });
    expect(document.querySelector("input.ae-git-token")).toBeNull();
    expect(document.body.innerHTML).not.toContain(TOKEN);
    expect(document.body.textContent).toContain("[token]");
    expect(JSON.stringify(set.mock.calls)).not.toContain(TOKEN);
  });

  it("reads the cards again after a company token is saved", async () => {
    const { context, calls } = setup({ "POST /v1/ae/git/company/token": ok({}) });
    await open(context);
    const before = calls.filter((c) => c.path === "/v1/ae/cards").length;
    byText("Add token").click();
    type(tokenInput(), TOKEN);
    byText("Save token").click();
    await flush();
    expect(calls.filter((c) => c.path === "/v1/ae/cards").length).toBe(before + 1);
    expect(document.body.innerHTML).not.toContain(TOKEN);
  });

  it("Clear asks first, then posts the owner", async () => {
    const { context, calls } = setup({ "POST /v1/ae/git/company/clear": ok({}) });
    await open(context);
    owner("fabrikam-labs").querySelectorAll("button")[1]!.click();
    expect(calls.some((c) => c.path === "/v1/ae/git/company/clear")).toBe(false);
    const confirm = [...document.querySelectorAll<HTMLButtonElement>(".ae-dialog button")].find((b) => b.textContent === "Clear token")!;
    confirm.click();
    await flush();
    expect(calls.find((c) => c.path === "/v1/ae/git/company/clear")!.body).toEqual({ owner: "fabrikam-labs" });
  });
});

describe("without AE_CARD_SECRETS_KEY", () => {
  it("replaces the inputs with the sentence naming the variable", async () => {
    const { context } = setup({ "GET /v1/ae/git/mine": ok(MINE({ key_configured: false, accounts: [] })) });
    await open(context);
    expect(NO_KEY_TEXT).toBe(`Set ${KEY_NAME} in the server's environment to save tokens here.`);
    expect(root().textContent).toContain(NO_KEY_TEXT);
    expect(byText("Connect another account")).toBeUndefined();
    expect(byText("Add token").disabled).toBe(true);
    expect(root().querySelector("input.ae-git-token")).toBeNull();
  });
});

describe("other users", () => {
  it("shows counts only and clears a user's tokens behind a confirm", async () => {
    const { context, calls } = setup({ "POST /v1/ae/git/users/clear": ok({ users: [] }) });
    await open(context);
    expect(root().textContent).toContain("Other users: 1 has 1 personal account connected.");
    expect(root().textContent).not.toMatch(/example-org\/|octo-user\/notes/);
    byText("Clear their tokens").click();
    expect(calls.some((c) => c.path === "/v1/ae/git/users/clear")).toBe(false);
    const confirm = [...document.querySelectorAll<HTMLButtonElement>(".ae-dialog button")].find((b) => b.textContent === "Clear their tokens")!;
    confirm.click();
    await flush();
    expect(calls.find((c) => c.path === "/v1/ae/git/users/clear")!.body).toEqual({ login: "other@example.com" });
    expect(root().textContent).toContain("nobody else has a personal account connected");
  });
});

describe("My GitHub accounts", () => {
  const CHECK = {
    github_login: "octo-user",
    expires_at: later,
    repos: [{ repo: "octo-user/notes", private: true }, { repo: "octo-user/site" }, { repo: "example-org/tools" }],
    already: [],
  };

  it("lists each account with its date, expiry and repo count, and the helper text", async () => {
    const { context, openExternal } = setup({});
    await open(context);
    const account = root().querySelector<HTMLElement>('[data-account="octo-user"]')!;
    expect(account.textContent).toMatch(/Saved .*expires .*6 repos/);
    expect([...account.querySelectorAll("button")].map((b) => b.textContent)).toEqual(["Replace", "Remove"]);
    expect(root().textContent).toContain("Only you see these. Read with your own token; never with the company's.");
    byText("Connect another account").click();
    expect(root().textContent).toContain(TOKEN_HINT);
    const link = root().querySelector<HTMLAnchorElement>("a.ae-git-link")!;
    expect(link.textContent).toBe("Make one on GitHub");
    expect(link.getAttribute("href")).toBe("https://github.com/settings/personal-access-tokens/new");
    link.click();
    expect(openExternal).toHaveBeenCalledWith("https://github.com/settings/personal-access-tokens/new");
  });

  it("checks, lists the repos, saves the ticked ones, and wipes the token after the save answers", async () => {
    const saved = MINE({
      revision: 8,
      accounts: [
        { account: "octo-user", github_login: "octo-user", saved_at: "2026-11-08T10:00:00Z", expires_at: later, repos: 2 },
      ],
    });
    const { context, calls, set } = setup({
      "POST /v1/ae/git/mine/check": ok(CHECK),
      "POST /v1/ae/git/mine/save": ok(saved),
    });
    await open(context);
    byText("Connect another account").click();
    const input = tokenInput();
    expect(input.type).toBe("password");
    expect(input.getAttribute("autocomplete")).toBe("off");
    type(input, TOKEN);
    byText("Check").click();
    await flush();
    expect(calls.find((c) => c.path === "/v1/ae/git/mine/check")!.body).toEqual({ token: TOKEN });
    expect(root().textContent).toContain("Signed in as octo-user. 3 repos visible.");
    const boxes = [...root().querySelectorAll<HTMLInputElement>("input.ae-git-pick")];
    expect(boxes.map((b) => b.dataset.repo)).toEqual(["octo-user/notes", "octo-user/site", "example-org/tools"]);
    expect(byText("Save 0 repos")).toBeDefined();
    boxes[0]!.checked = true;
    boxes[0]!.dispatchEvent(new Event("change", { bubbles: true }));
    boxes[1]!.checked = true;
    boxes[1]!.dispatchEvent(new Event("change", { bubbles: true }));
    expect(byText("Save 2 repos")).toBeDefined();
    byText("Save 2 repos").click();
    await flush();
    const post = calls.find((c) => c.path === "/v1/ae/git/mine/save")!;
    expect(post.body).toEqual({ token: TOKEN, repos: ["octo-user/notes", "octo-user/site"], revision: 7 });
    expect(document.querySelector("input.ae-git-token")).toBeNull();
    expect(document.body.innerHTML).not.toContain(TOKEN);
    expect(JSON.stringify(set.mock.calls)).not.toContain(TOKEN);
    expect(root().querySelector('[data-account="octo-user"]')!.textContent).toContain("2 repos");
  });

  it("Cancel throws the token away without saving", async () => {
    const { context, calls } = setup({ "POST /v1/ae/git/mine/check": ok(CHECK) });
    await open(context);
    byText("Connect another account").click();
    type(tokenInput(), TOKEN);
    byText("Check").click();
    await flush();
    // The Cancel of the connect form, not the GitHub App box's.
    [...root().querySelectorAll<HTMLButtonElement>('[data-part="mine"] button')].find((b) => b.textContent === "Cancel")!.click();
    expect(document.querySelector("input.ae-git-token")).toBeNull();
    expect(document.body.innerHTML).not.toContain(TOKEN);
    expect(calls.some((c) => c.path === "/v1/ae/git/mine/save")).toBe(false);
  });

  it("a refused check keeps the form, names the problem, and leaves the token out of the text", async () => {
    const { context } = setup({
      "POST /v1/ae/git/mine/check": () => ({
        ok: false,
        status: 422,
        body: { error: { code: "token_refused", message: `GitHub refused this token ${TOKEN}` } },
      }),
    });
    await open(context);
    byText("Connect another account").click();
    type(tokenInput(), TOKEN);
    byText("Check").click();
    await flush();
    expect(root().querySelector('[role="alert"]')!.textContent).toContain("GitHub refused this token");
    expect(root().textContent).not.toContain(TOKEN);
  });

  it("a stale revision wipes the token, shows the current list and says to paste again", async () => {
    const current = MINE({ revision: 9, accounts: [] });
    const { context } = setup({
      "POST /v1/ae/git/mine/check": ok(CHECK),
      "POST /v1/ae/git/mine/save": () => ({
        ok: false,
        status: 409,
        body: { error: { code: "stale_revision", message: "changed", current } },
      }),
    });
    await open(context);
    byText("Connect another account").click();
    type(tokenInput(), TOKEN);
    byText("Check").click();
    await flush();
    byText("Save 0 repos").click();
    await flush();
    expect(document.body.innerHTML).not.toContain(TOKEN);
    expect(root().textContent).toContain("paste the token again");
    expect(root().querySelector('[data-account="octo-user"]')).toBeNull();
  });

  it("Remove asks first, then posts the account", async () => {
    const { context, calls } = setup({ "POST /v1/ae/git/mine/clear": ok(MINE({ accounts: [] })) });
    await open(context);
    byText("Remove").click();
    expect(calls.some((c) => c.path === "/v1/ae/git/mine/clear")).toBe(false);
    [...document.querySelectorAll<HTMLButtonElement>(".ae-dialog button")].find((b) => b.textContent === "Remove")!.click();
    await flush();
    expect(calls.find((c) => c.path === "/v1/ae/git/mine/clear")!.body).toEqual({ account: "octo-user" });
    expect(root().querySelector('[data-account="octo-user"]')).toBeNull();
  });
});

describe("the panel closing", () => {
  it("wipes a typed token", async () => {
    const { context } = setup({});
    opened.push(openCardsPanel(context, { into: document.body, focus: "git" }));
    await flush();
    byText("Connect another account").click();
    const input = tokenInput();
    type(input, TOKEN);
    opened.pop()!.close();
    expect(input.value).toBe("");
  });
});

// The GitHub App box (2026-12-18, option A): the App ID and key once, then which token each
// company account reads with. The key is made up and never real.
describe("the GitHub App", () => {
  // Split so the leak scan does not read the fixture as a real key header.
  const PEM = `${"-----"}BEGIN RSA PRIVATE KEY----- ${"QUJDRA".repeat(30)} -----END RSA PRIVATE KEY-----`;
  const ACCOUNTS: CompanyTokenOwner[] = [
    { owner: "contoso", env_name: "AE_GIT_TOKEN_CONTOSO", source: "missing", fallback: true },
    { owner: "example-org", env_name: "AE_GIT_TOKEN_EXAMPLE_ORG", source: "missing", fallback: true },
    { owner: "fabrikam-labs", env_name: "AE_GIT_TOKEN_FABRIKAM_LABS", source: "missing", fallback: true },
  ];
  const SAVED: CompanyApp = {
    configured: true,
    source: "saved",
    app_id: "1234567",
    app_slug: "example-reader",
    app_name: "Example Git reader",
    saved_by: "owner@example.com",
    saved_at: new Date().toISOString(),
    installed: { contoso: true, "example-org": true, "fabrikam-labs": false },
    installed_on: ["contoso", "example-org"],
    used: { contoso: { source: "app" }, "example-org": { source: "app" }, "fabrikam-labs": null },
  };
  const box = () => root().querySelector<HTMLElement>('[data-part="app"]')!;
  const appId = () => box().querySelector<HTMLInputElement>('input[aria-label="GitHub App ID"]')!;
  const appKey = () => box().querySelector<HTMLInputElement>("input.ae-git-app-key")!;
  const withApp = (app: CompanyApp | undefined, routes: Parameters<typeof setup>[0] = {}) =>
    setup({ "GET /v1/ae/cards": ok(cards(ACCOUNTS, app)), ...routes }, ACCOUNTS);

  it("keeps every hint and helper line to 140 characters", () => {
    for (const text of [APP_HINT, APP_ID_HINT, APP_KEY_HINT, APP_NOT_SET, APP_SAVE_NOTE, SOURCE_HINT, INSTALL_HINT, READS_APP_PENDING, READS_APP_FAILED]) {
      expect(text.length).toBeLessThanOrEqual(HINT_MAX);
    }
  });

  it("before a key: heads Company repos with the two inputs, and each account names the server token", async () => {
    const { context } = withApp(undefined);
    await open(context);
    const company = root().querySelector('[data-part="company"]')!;
    expect(company.firstElementChild?.nextElementSibling?.nextElementSibling).toBe(box());
    expect(box().dataset.configured).toBe("false");
    expect(box().textContent).toContain(APP_NOT_SET);
    expect(box().textContent).toContain(APP_ID_HINT);
    expect(box().textContent).toContain(APP_KEY_HINT);
    expect(box().textContent).toContain(APP_SAVE_NOTE);
    expect(appKey().type).toBe("password");
    expect(appKey().getAttribute("autocomplete")).toBe("off");
    for (const name of ["contoso", "example-org", "fabrikam-labs"]) {
      const tag = owner(name).querySelector<HTMLElement>(".ae-git-src")!;
      expect(tag.dataset.src).toBe("server");
      expect(tag.textContent).toBe("Server token");
      expect(tag.title).toBe(SOURCE_HINT);
      expect(owner(name).textContent).toContain(READS_SERVER);
      expect(owner(name).textContent).not.toContain("Not set");
      expect([...owner(name).querySelectorAll("button")].map((b) => b.textContent)).toEqual(["Add token"]);
    }
  });

  it("an account with no server token either still says Not set", async () => {
    const { context } = setup({}, [{ owner: "contoso", env_name: "AE_GIT_TOKEN_CONTOSO", source: "missing", fallback: false }]);
    await open(context);
    expect(owner("contoso").textContent).toContain("Not set. Set AE_GIT_TOKEN_CONTOSO");
    expect(owner("contoso").querySelector(".ae-git-src")).toBeNull();
  });

  it("checks and saves the pair, then wipes both inputs and reads the cards again", async () => {
    const { context, calls, set } = withApp(undefined, { "POST /v1/ae/git/company/app": ok({ app: SAVED }) });
    await open(context);
    const before = calls.filter((c) => c.path === "/v1/ae/cards").length;
    type(appId(), "1234567");
    type(appKey(), PEM);
    byText("Check and save").click();
    await flush();
    const post = calls.find((c) => c.path === "/v1/ae/git/company/app")!;
    expect(post.method).toBe("POST");
    expect(post.body).toEqual({ app_id: "1234567", private_key: PEM });
    expect(calls.filter((c) => c.path === "/v1/ae/cards").length).toBe(before + 1);
    expect(document.body.innerHTML).not.toContain("QUJDRA");
    expect(JSON.stringify(set.mock.calls)).not.toContain("QUJDRA");
    expect(document.body.textContent).toContain("Saved the GitHub App.");
  });

  it("a refused pair wipes the key, keeps the ID, and keeps the key out of the error", async () => {
    const { context } = withApp(undefined, {
      "POST /v1/ae/git/company/app": () => ({
        ok: false,
        status: 422,
        body: { error: { code: "invalid_input", message: `GitHub refused ${PEM}` } },
      }),
    });
    await open(context);
    type(appId(), "1234567");
    type(appKey(), PEM);
    byText("Check and save").click();
    await flush();
    expect(appKey().value).toBe("");
    expect(appId().value).toBe("1234567");
    expect(box().querySelector(".ae-card-error")!.textContent).toContain("GitHub refused [token]");
    expect(document.body.innerHTML).not.toContain("QUJDRA");
  });

  it("asks for both before posting", async () => {
    const { context, calls } = withApp(undefined);
    await open(context);
    type(appId(), "1234567");
    byText("Check and save").click();
    await flush();
    expect(calls.some((c) => c.path === "/v1/ae/git/company/app")).toBe(false);
    expect(box().textContent).toContain("Fill in both the App ID and the private key.");
  });

  it("after saving: names the app, who saved it and the install count; each account says which token it reads with", async () => {
    const { context, openExternal } = withApp(SAVED);
    await open(context);
    expect(box().dataset.configured).toBe("true");
    expect(box().textContent).toContain(
      "Example Git reader, App ID 1234567. Saved by owner@example.com today. Installed on 2 of 3 accounts.",
    );
    expect(box().querySelector("input")).toBeNull();
    expect([...box().querySelectorAll("button.ae-git-btn")].map((b) => b.textContent)).toEqual(["Replace", "Clear"]);
    for (const name of ["contoso", "example-org"]) {
      expect(owner(name).querySelector<HTMLElement>(".ae-git-src")!.dataset.src).toBe("app");
      expect(owner(name).textContent).toContain(READS_APP);
      expect(owner(name).querySelector("a")).toBeNull();
    }
    const missing = owner("fabrikam-labs");
    expect(missing.querySelector<HTMLElement>(".ae-git-src")!.dataset.src).toBe("server");
    expect(missing.textContent).toContain(READS_SERVER_NO_APP);
    const link = missing.querySelector<HTMLAnchorElement>("a.ae-git-link")!;
    expect(link.textContent).toBe("Install the app here");
    expect(link.href).toBe("https://github.com/apps/example-reader/installations/new");
    link.click();
    expect(openExternal).toHaveBeenCalledWith("https://github.com/apps/example-reader/installations/new");
    expect([...missing.querySelectorAll("button")].map((b) => b.textContent)).toEqual(["Add token"]);
  });

  it("an installed app that no Git load has used yet shows a neutral tag, never green", async () => {
    const { context } = withApp({ ...SAVED, used: { contoso: null, "example-org": null } });
    await open(context);
    const tag = owner("contoso").querySelector<HTMLElement>(".ae-git-src")!;
    expect(tag.dataset.src).toBe("pending");
    expect(tag.textContent).toBe("App installed, not used yet");
    expect(owner("contoso").textContent).toContain(READS_APP_PENDING);
  });

  it("an installed app whose token failed shows the amber server token tag with the reason", async () => {
    const { context } = withApp({
      ...SAVED,
      used: { contoso: { source: "server", reason: "GitHub rejected the App key" }, "example-org": { source: "app" } },
    });
    await open(context);
    expect(owner("contoso").querySelector<HTMLElement>(".ae-git-src")!.dataset.src).toBe("server");
    expect(owner("contoso").textContent).toContain(READS_APP_FAILED);
    expect(owner("contoso").textContent).toContain("GitHub rejected the App key");
    expect(owner("example-org").querySelector<HTMLElement>(".ae-git-src")!.dataset.src).toBe("app");
  });

  it("the key hint does not claim agents cannot read the key", () => {
    expect(APP_KEY_HINT).not.toMatch(/agent/i);
  });

  it("a saved account token still shows as today and wins over the app", async () => {
    const saved: CompanyTokenOwner = { ...OWNERS[1]!, owner: "contoso", env_name: "AE_GIT_TOKEN_CONTOSO" };
    const { context } = setup({ "GET /v1/ae/cards": ok(cards([saved], SAVED)) }, [saved]);
    await open(context);
    expect(owner("contoso").textContent).toContain("Saved by owner@example.com on");
    expect(owner("contoso").querySelector(".ae-git-src")).toBeNull();
  });

  it("Replace opens the form; Cancel closes it and keeps the saved app", async () => {
    const { context } = withApp(SAVED);
    await open(context);
    byText("Replace").click();
    expect(appKey()).not.toBeNull();
    type(appKey(), PEM);
    byText("Cancel").click();
    expect(box().querySelector("input")).toBeNull();
    expect(document.body.innerHTML).not.toContain("QUJDRA");
  });

  it("Clear asks first, then posts an empty body", async () => {
    const { context, calls } = withApp(SAVED, { "POST /v1/ae/git/company/app/clear": ok({ app: { configured: false } }) });
    await open(context);
    [...box().querySelectorAll<HTMLButtonElement>("button")].find((b) => b.textContent === "Clear")!.click();
    expect(calls.some((c) => c.path === "/v1/ae/git/company/app/clear")).toBe(false);
    const confirm = [...document.querySelectorAll<HTMLButtonElement>(".ae-dialog button")].find((b) => b.textContent === "Clear app")!;
    confirm.click();
    await flush();
    expect(calls.find((c) => c.path === "/v1/ae/git/company/app/clear")!.body).toEqual({});
  });

  it("an app set in the server's environment has no Replace or Clear", async () => {
    const { context } = withApp({ ...SAVED, source: "env", saved_by: null, saved_at: null });
    await open(context);
    expect(box().textContent).toContain("App ID 1234567. Set in the server's environment.");
    expect(box().querySelectorAll("button.ae-git-btn").length).toBe(0);
  });

  it("without AE_CARD_SECRETS_KEY the app inputs are disabled", async () => {
    const { context } = withApp(undefined, { "GET /v1/ae/git/mine": ok(MINE({ key_configured: false, accounts: [] })) });
    await open(context);
    expect(appId().disabled).toBe(true);
    expect(appKey().disabled).toBe(true);
    expect(byText("Check and save").disabled).toBe(true);
  });
});
