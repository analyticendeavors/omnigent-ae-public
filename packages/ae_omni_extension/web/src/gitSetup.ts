// The Git card's tokens on the Services tab (2026-11-08, card setup part 3; in "Change here" since 2026-12-23,
// cardSetup.ts): the company tokens per
// GitHub account, the count of other admins' personal accounts, and "My GitHub accounts".
//
// One section object lives as long as the page, and its node is moved into the Git row once and never built
// again, so a token typed here survives every read. An answer that changes nothing draws nothing. The token lives only in a password-type input and in `pending` until the
// save (or the cancel) answers; then both are wiped. It is never put in storage, a URL, a log, a
// toast or an error line (gitSetupApi.ts also cuts it out of any server text).

import type { ExtensionContext } from "@omnigent/extension-sdk";
import { describeError } from "./api";
import type { CardRow } from "./cardState";
import { openDialog } from "./dialog";
import { el } from "./dom";
import { hint } from "./hint";
import {
  type CheckAnswer,
  type CompanyApp,
  type CompanyTokenOwner,
  type MineAccount,
  type MineAnswer,
  type UsersAnswer,
  checkToken,
  clearCompanyApp,
  clearCompanyToken,
  clearMine,
  clearUser,
  fetchMine,
  fetchUsers,
  mineConflict,
  saveCompanyApp,
  saveCompanyToken,
  saveMine,
} from "./gitSetupApi";

export const KEY_NAME = "AE_CARD_SECRETS_KEY";
export const NO_KEY_TEXT = `Set ${KEY_NAME} in the server's environment to save tokens here.`;
export const TOKEN_HINT =
  "A fine-grained token, read only: Metadata, Contents, Pull requests, Dependabot alerts, Actions.";
export const NEW_TOKEN_URL = "https://github.com/settings/personal-access-tokens/new";
export const MINE_RULE = "Only you see these. Read with your own token; never with the company's.";
export const COMPANY_RULE = "Every admin sees these. Admins edit them.";
// The GitHub App box at the head of Company repos (2026-12-18, option A of the vote). Every
// line here is a hint or helper text: 140 characters at most (gitSetup.test.ts checks).
export const APP_HINT = "Lets the Git card read with its own GitHub budget instead of the server token's.";
export const APP_NOT_SET = "Not set up. Gives the Git card its own budget.";
export const APP_ID_HINT = "The number at the top of the app's settings page on GitHub. Digits only.";
export const APP_KEY_HINT =
  "Paste the whole .pem file. Saved encrypted on the server; it never comes back to this page.";
export const APP_SAVE_NOTE = "GitHub checks the pair before it is saved.";
export const SOURCE_HINT =
  "Which token this account's reads use. GitHub App: its own budget. Server token: shares your 5,000 an hour with every chat.";
export const READS_APP = "Reads with the GitHub App, its own budget.";
export const READS_APP_PENDING = "The app is installed here. The next Git load shows which token it reads with.";
export const READS_APP_FAILED = "The app's token failed, so it reads with the server token and shares its budget.";
export const READS_SERVER = "Reads with the server token, so it shares your budget.";
export const READS_SERVER_NO_APP = "App not installed here, so it shares the server token's budget.";
export const INSTALL_HINT = "Opens GitHub to install the app on this account, with access to all repositories.";

/** GitHub's page that installs the App on another account. */
export function installUrl(slug: string): string {
  return `https://github.com/apps/${encodeURIComponent(slug)}/installations/new`;
}

/** An expiry this close shows as a warning. */
export const EXPIRY_WARN_DAYS = 14;

const DAY_MS = 86_400_000;

export interface GitSetup {
  node: HTMLElement;
  /** Draw the company rows from the Git card's row in the latest cards answer. */
  update: (row: CardRow, frozen: boolean) => void;
  /** Read the personal accounts and the other admins' counts, until both were read once. */
  load: () => void;
  /** The panel closed: wipe anything typed. */
  dispose: () => void;
}

export interface GitSetupOptions {
  say: (text: string | null) => void;
  /** Read the cards again after a company token changed (the panel redraws from it). */
  refreshCards: () => Promise<void>;
}

/** The owners the Git card lists, from its token field (`owners`) or the row itself. */
export function companyOwners(row: CardRow): CompanyTokenOwner[] {
  const holder = row as CardRow & { owners?: CompanyTokenOwner[] };
  const field = row.fields.find((item) => item.env === "AE_GIT_TOKEN_") as
    | (CardRow["fields"][number] & { owners?: CompanyTokenOwner[] })
    | undefined;
  const found = field?.owners ?? holder.owners;
  return Array.isArray(found) ? found : [];
}

/** The Git card's GitHub App status, from its token field (`app`) or the row itself. */
export function companyApp(row: CardRow | null): CompanyApp {
  if (!row) return { configured: false };
  const field = row.fields.find((item) => item.env === "AE_GIT_TOKEN_") as
    | (CardRow["fields"][number] & { app?: CompanyApp })
    | undefined;
  const found = field?.app ?? (row as CardRow & { app?: CompanyApp }).app;
  return found && typeof found === "object" ? found : { configured: false };
}

/** "today" for a date that is today, else "on Dec 18"; null when unreadable. */
export function whenWords(iso: string | null | undefined, now = new Date()): string | null {
  const when = iso ? new Date(iso) : null;
  if (!when || Number.isNaN(when.getTime())) return null;
  return when.toDateString() === now.toDateString() ? "today" : `on ${dayOf(iso)}`;
}

export function dayOf(iso: string | null | undefined): string | null {
  const when = iso ? new Date(iso) : null;
  return when && !Number.isNaN(when.getTime())
    ? when.toLocaleDateString(undefined, { month: "short", day: "numeric" })
    : null;
}

/** True when the expiry is within the warning window or already past. */
export function expirySoon(iso: string | null | undefined, now = Date.now()): boolean {
  const when = iso ? new Date(iso).getTime() : Number.NaN;
  return !Number.isNaN(when) && when - now <= EXPIRY_WARN_DAYS * DAY_MS;
}

const plural = (n: number, one: string) => `${n} ${one}${n === 1 ? "" : "s"}`;

function savedWords(by: string | null | undefined, at: string | null | undefined): string {
  const day = dayOf(at);
  return `Saved${by ? ` by ${by}` : ""}${day ? ` on ${day}` : ""}`;
}

function expiryNode(iso: string | null | undefined): HTMLElement | null {
  const day = dayOf(iso);
  if (!day) return null;
  const soon = expirySoon(iso);
  return el(
    "span",
    { class: "ae-git-expiry", "data-tone": soon ? "warn" : "ok" },
    `${soon && new Date(iso as string).getTime() < Date.now() ? "expired" : "expires"} ${day}`,
  );
}

/** *name* is what a screen reader hears where the words alone would not say whose token it is; it starts with them. */
function button(label: string, title: string, onClick: () => void, quiet = true, name?: string): HTMLButtonElement {
  const node = el(
    "button",
    { type: "button", class: quiet ? "btn btn-quiet ae-git-btn" : "btn ae-git-btn", title, "aria-label": name },
    label,
  );
  node.addEventListener("click", onClick);
  return node;
}

/** A password-type input: no autofill, no spellcheck, never named, so nothing remembers it. */
function tokenInput(id: string): HTMLInputElement {
  return el("input", {
    type: "password",
    id,
    class: "ae-card-input ae-git-token",
    autocomplete: "off",
    spellcheck: "false",
    autocapitalize: "off",
    placeholder: "github_pat_...",
  });
}

/** Whose token the box takes, over the box: it is one box for every account (2026-12-23). */
const tokenLabel = (input: HTMLInputElement, whose: string): HTMLElement =>
  el("label", { class: "ae-card-field-label ae-git-token-label", for: input.id }, `Token for ${whose}`);

function externalLink(context: ExtensionContext, url: string, label: string, title?: string): HTMLAnchorElement {
  const link = el(
    "a",
    { href: url, target: "_blank", rel: "noopener noreferrer", class: "ae-git-link", ...(title ? { title } : {}) },
    label,
  );
  link.addEventListener("click", (event) => {
    const open = context.navigation?.openExternal;
    if (!open) return;
    event.preventDefault();
    Promise.resolve(open(url)).catch(() => undefined);
  });
  return link;
}

function hintLine(context: ExtensionContext, text = TOKEN_HINT): HTMLElement {
  return el("p", { class: "ae-card-field-status ae-git-hint" }, text, " ", externalLink(context, NEW_TOKEN_URL, "Make one on GitHub"));
}

/** The coloured tag that names the token an account's reads use. */
function sourceTag(kind: "app" | "server" | "pending"): HTMLElement {
  return el(
    "span",
    { class: "ae-git-src", "data-src": kind, title: SOURCE_HINT },
    kind === "app" ? "GitHub App" : kind === "server" ? "Server token" : "App installed, not used yet",
  );
}

/** One account: its name and tag at the left, its buttons at the right of the same line, the words beneath. */
function accountLine(name: string, tag: HTMLElement | null, actions: HTMLElement[], ...words: Array<Node | string | null>): HTMLElement {
  return el(
    "div",
    { class: "ae-git-acct" },
    el("div", { class: "ae-git-who" }, el("strong", {}, name), tag && " ", tag),
    actions.length ? el("div", { class: "ae-git-acts" }, ...actions) : null,
    el("p", { class: "ae-git-line" }, ...words),
  );
}

function confirmDialog(
  opener: HTMLElement,
  title: string,
  words: string,
  action: string,
  onConfirm: () => void,
): void {
  const cancel = button("Cancel", "Close without changing anything", () => dialog.close());
  const ok = button(action, words, () => {
    dialog.close();
    onConfirm();
  }, false);
  const dialog = openDialog({
    title,
    id: "ae-git-confirm",
    opener,
    body: el("div", {}, el("p", {}, words), el("div", { class: "ae-card-save-row" }, ok, cancel)),
  });
}

export function createGitSetup(context: ExtensionContext, options: GitSetupOptions): GitSetup {
  const { say } = options;
  let row: CardRow | null = null;
  let drawnFrom = "";
  let frozen = false;
  let mine: MineAnswer | null = null;
  let users: UsersAnswer | null = null;
  let mineError: string | null = null;
  let usersError: string | null = null;
  let loading = false;
  let loaded = false;
  let busy = false;
  let disposed = false;
  /** The company owner whose token form is open. */
  let companyOpen: string | null = null;
  /** The connect form: closed, token typed (checking), or checked with repos to pick. */
  let connect: { open: boolean; account: string | null; checked: CheckAnswer | null; picks: Set<string>; problem: string | null } = {
    open: false,
    /** The account whose token is replaced; null for a new one. */
    account: null,
    checked: null,
    picks: new Set(),
    problem: null,
  };
  /** The token between Check and Save. Wiped with the input. */
  let pending: string | null = null;
  let companyProblem: string | null = null;
  /** The App form is open over a saved App (Replace); with no App saved it is always open. */
  let appOpen = false;
  let appProblem: string | null = null;

  const node = el("div", { class: "ae-git-setup", "data-git-setup": "" });
  // One input per form, kept across redraws so a typed token is not lost to a refresh; the
  // forms are rebuilt around them.
  const connectInput = tokenInput("ae-git-connect-token");
  const companyInput = tokenInput("ae-git-company-token");
  const appIdInput = el("input", {
    type: "text",
    class: "ae-card-input",
    inputmode: "numeric",
    autocomplete: "off",
    spellcheck: "false",
    "aria-label": "GitHub App ID",
    placeholder: "1234567",
  });
  // Single line on purpose: the server rebuilds the PEM from a key whose newlines were lost.
  const appKeyInput = tokenInput("ae-git-app-key");
  appKeyInput.setAttribute("aria-label", "GitHub App private key");
  appKeyInput.placeholder = "Paste the whole .pem file, BEGIN line to END line";
  appKeyInput.className = "ae-card-input ae-git-app-key";

  function wipeConnect(): void {
    connectInput.value = "";
    pending = null;
    connect = { open: false, account: null, checked: null, picks: new Set(), problem: null };
  }
  function wipeCompany(): void {
    companyInput.value = "";
    companyOpen = null;
  }
  /** Open the token form of *owner*. The box is shared, so a token pasted for another account goes first. */
  function openCompany(owner: string): void {
    if (companyOpen !== owner) wipeCompany();
    companyOpen = owner;
    companyProblem = null;
    draw();
    companyInput.focus();
  }
  function wipeApp(keepId = false): void {
    appKeyInput.value = "";
    if (!keepId) appIdInput.value = "";
  }

  const keyKnown = (): boolean => mine !== null;
  const keyOk = (): boolean => mine?.key_configured === true;

  async function loadAll(): Promise<void> {
    if (loading || disposed) return;
    loading = true;
    const [m, u] = await Promise.allSettled([fetchMine(context), fetchUsers(context)]);
    loading = false;
    if (disposed) return;
    // A failed read is not a read: load() tries again.
    loaded = m.status === "fulfilled" && u.status === "fulfilled";
    mine = m.status === "fulfilled" ? m.value : mine;
    mineError = m.status === "rejected" ? describeError(m.reason) : null;
    users = u.status === "fulfilled" ? u.value : users;
    usersError = u.status === "rejected" ? describeError(u.reason) : null;
    draw();
  }

  // ── company tokens ─────────────────────────────────────────────────────────

  async function submitCompany(owner: string): Promise<void> {
    const token = companyInput.value;
    if (!token.trim() || busy) return;
    busy = true;
    companyProblem = null;
    draw();
    try {
      await saveCompanyToken(context, { owner, token });
      say(`Saved the token for ${owner}.`);
    } catch (error) {
      companyProblem = describeError(error);
    } finally {
      // Wiped on any answer.
      wipeCompany();
      busy = false;
    }
    await options.refreshCards().catch(() => undefined);
    draw();
  }

  async function removeCompany(owner: string): Promise<void> {
    if (busy) return;
    busy = true;
    companyProblem = null;
    draw();
    try {
      await clearCompanyToken(context, owner);
      say(`Removed the saved token for ${owner}.`);
    } catch (error) {
      companyProblem = describeError(error);
    } finally {
      busy = false;
    }
    await options.refreshCards().catch(() => undefined);
    draw();
  }

  function tokenForm(
    input: HTMLInputElement,
    whose: string,
    save: { label: string; title: string; run: () => void },
    cancel: () => void,
    disabled: boolean,
  ): HTMLElement {
    input.disabled = busy || disabled;
    const go = button(save.label, save.title, save.run, false, `${save.label} for ${whose}`);
    go.disabled = busy || disabled;
    const stop = button("Cancel", "Close this without saving", cancel, true, `Cancel the token for ${whose}`);
    stop.disabled = busy;
    input.onkeydown = (event) => {
      if (event.key === "Enter") {
        event.preventDefault();
        save.run();
      }
    };
    return el("div", { class: "ae-git-form" }, tokenLabel(input, whose), input, el("div", { class: "ae-card-save-row" }, go, stop), hintLine(context));
  }

  async function submitApp(): Promise<void> {
    const appId = appIdInput.value.trim();
    const key = appKeyInput.value;
    if (busy) return;
    if (!appId || !key.trim()) {
      appProblem = "Fill in both the App ID and the private key.";
      draw();
      return;
    }
    busy = true;
    appProblem = null;
    draw();
    let saved = false;
    try {
      await saveCompanyApp(context, { app_id: appId, private_key: key });
      saved = true;
      say("Saved the GitHub App.");
    } catch (error) {
      appProblem = describeError(error);
    } finally {
      // The key is wiped on any answer; the ID stays after a refusal so it can be fixed.
      wipeApp(!saved);
      if (saved) appOpen = false;
      busy = false;
    }
    await options.refreshCards().catch(() => undefined);
    draw();
  }

  async function removeApp(): Promise<void> {
    if (busy) return;
    busy = true;
    appProblem = null;
    draw();
    try {
      await clearCompanyApp(context);
      say("Cleared the GitHub App.");
    } catch (error) {
      appProblem = describeError(error);
    } finally {
      busy = false;
    }
    await options.refreshCards().catch(() => undefined);
    draw();
  }

  function appForm(app: CompanyApp): HTMLElement {
    const canType = keyOk() && !frozen;
    appIdInput.disabled = busy || !canType;
    appKeyInput.disabled = busy || !canType;
    const go = button("Check and save", "Ask GitHub to accept the App ID and key, then save them", () => void submitApp(), false);
    go.disabled = busy || !canType;
    const stop = button(
      "Cancel",
      app.configured ? "Close this and keep the saved app" : "Empty both boxes without saving",
      () => {
        wipeApp();
        appOpen = false;
        appProblem = null;
        draw();
      },
    );
    stop.disabled = busy;
    for (const input of [appIdInput, appKeyInput]) {
      input.onkeydown = (event) => {
        if (event.key === "Enter") {
          event.preventDefault();
          void submitApp();
        }
      };
    }
    return el(
      "div",
      { class: "ae-git-form" },
      el("div", { class: "ae-card-field-label ae-git-sub" }, "App ID", hint(APP_ID_HINT, "the App ID")),
      appIdInput,
      el("div", { class: "ae-card-field-status" }, APP_ID_HINT),
      el("div", { class: "ae-card-field-label ae-git-sub" }, "Private key", hint(APP_KEY_HINT, "the private key")),
      appKeyInput,
      el("div", { class: "ae-card-field-status" }, APP_KEY_HINT),
      el("div", { class: "ae-card-save-row ae-git-wrap" }, go, stop, el("span", { class: "ae-card-field-status" }, APP_SAVE_NOTE)),
    );
  }

  function appBox(owners: CompanyTokenOwner[]): HTMLElement {
    const app = companyApp(row);
    const head: Array<Node | string | null> = [el("strong", {}, "GitHub App"), hint(APP_HINT, "the GitHub App")];
    let formOpen = !app.configured || appOpen;
    if (app.configured) {
      const installed = owners.filter((owner) => app.installed?.[owner.owner] === true).length;
      const saved =
        app.source === "env"
          ? "Set in the server's environment."
          : `Saved${app.saved_by ? ` by ${app.saved_by}` : ""}${whenWords(app.saved_at) ? ` ${whenWords(app.saved_at)}` : ""}.`;
      head.push(
        el(
          "span",
          { class: "ae-git-app-state" },
          el("strong", {}, app.app_name || app.app_slug || "The app"),
          `, App ID ${app.app_id ?? "unknown"}. ${saved} Installed on ${installed} of ${plural(owners.length, "account")}.`,
        ),
      );
      if (app.source !== "env") {
        const replace = button("Replace", "Paste a new App ID and private key", () => {
          appOpen = true;
          appProblem = null;
          draw();
          appIdInput.focus();
        });
        replace.disabled = busy || !keyOk() || frozen;
        const clear = button("Clear", "Delete the saved app; reads go back to the server token", () =>
          confirmDialog(
            clear,
            "Clear the GitHub App?",
            "The App ID and key are deleted. The Git card reads with the server token until an app is saved again.",
            "Clear app",
            () => void removeApp(),
          ),
        );
        clear.disabled = busy || frozen;
        head.push(el("span", { class: "ae-git-app-actions" }, replace, clear));
      } else {
        formOpen = false;
      }
    } else {
      head.push(el("span", { class: "ae-card-field-status" }, APP_NOT_SET));
    }
    return el(
      "div",
      { class: "ae-git-app", tabindex: "-1", "data-part": "app", "data-configured": app.configured ? "true" : "false" },
      el("div", { class: "ae-git-app-head" }, ...head),
      formOpen ? appForm(app) : null,
      appProblem ? el("p", { class: "ae-card-error", role: "alert" }, appProblem) : null,
    );
  }

  function companyRow(owner: CompanyTokenOwner): HTMLElement {
    const editing = companyOpen === owner.owner;
    let tag: HTMLElement | null = null;
    let status: Array<Node | string | null>;
    const actions: HTMLElement[] = [];
    const canType = keyOk() && !frozen;
    if (owner.source === "env") {
      status = [`Token from the server's environment, `, el("code", {}, owner.env_name), "."];
    } else if (owner.source === "saved") {
      status = [savedWords(owner.saved_by, owner.saved_at), owner.github_login ? ` (${owner.github_login})` : "", ", ", expiryNode(owner.expires_at) ?? "no expiry known", "."];
      const replace = button("Replace", `Replace the saved token for ${owner.owner}`, () => openCompany(owner.owner), true, `Replace the token for ${owner.owner}`);
      replace.disabled = busy || !canType;
      const clear = button("Clear", `Remove the saved token for ${owner.owner}`, () =>
        confirmDialog(
          clear,
          `Clear the token for ${owner.owner}?`,
          `The saved token for ${owner.owner} is deleted. Company reads for it stop until a token is set again.`,
          "Clear token",
          () => void removeCompany(owner.owner),
        ),
        true,
        `Clear the token for ${owner.owner}`,
      );
      clear.disabled = busy || frozen;
      actions.push(replace, clear);
    } else {
      // Name the token this account really reads with (2026-12-18): the App when it is
      // installed here, else AE_GITHUB_TOKEN when the server has one, else nothing.
      const app = companyApp(row);
      const installed = app.configured ? app.installed?.[owner.owner] : undefined;
      const install =
        app.configured && installed === false && app.app_slug
          ? externalLink(context, installUrl(app.app_slug), "Install the app here", INSTALL_HINT)
          : null;
      // The green tag needs proof: the last Git load read this account with the app's token.
      const used = app.configured ? app.used?.[owner.owner] : undefined;
      if (installed === true && used?.source === "app") {
        [tag, status] = [sourceTag("app"), [READS_APP]];
      } else if (installed === true && used?.source === "server") {
        [tag, status] = [sourceTag("server"), [READS_APP_FAILED, used.reason ? ` (${used.reason}).` : ""]];
      } else if (installed === true) {
        [tag, status] = [sourceTag("pending"), [READS_APP_PENDING]];
      } else if (owner.fallback === true) {
        [tag, status] = [sourceTag("server"), installed === false ? [READS_SERVER_NO_APP, install && " ", install] : [READS_SERVER]];
      } else {
        status = [`Not set. Set `, el("code", {}, owner.env_name), " in the server's environment, or add a token here.", install && " ", install];
      }
      const add = button("Add token", `Add a token for ${owner.owner}; a saved token wins over the app`, () => openCompany(owner.owner), true, `Add token for ${owner.owner}`);
      add.disabled = busy || !canType;
      actions.push(add);
    }
    return el(
      "li",
      { class: "ae-git-item", tabindex: "-1", "data-owner": owner.owner, "data-source": owner.source },
      accountLine(owner.owner, tag, actions, ...status),
      editing && canType
        ? tokenForm(
            companyInput,
            owner.owner,
            {
              label: "Save token",
              title: `Check the token with GitHub and save it for ${owner.owner}`,
              run: () => void submitCompany(owner.owner),
            },
            () => {
              wipeCompany();
              draw();
            },
            false,
          )
        : null,
    );
  }

  function companyBlock(): HTMLElement {
    const owners = row ? companyOwners(row) : [];
    return el(
      "section",
      { class: "ae-git-block", tabindex: "-1", "data-part": "company" },
      el("h5", {}, "Company repos"),
      el("p", { class: "ae-card-field-status" }, COMPANY_RULE),
      mine && !mine.key_configured ? el("p", { class: "ae-card-field-status ae-git-nokey", role: "status" }, NO_KEY_TEXT) : null,
      appBox(owners),
      owners.length
        ? el("ul", { class: "ae-git-list" }, ...owners.map(companyRow))
        : el("p", { class: "ae-card-field-status" }, "No GitHub account is listed for the company repos yet."),
      companyProblem ? el("p", { class: "ae-card-error", role: "alert" }, companyProblem) : null,
    );
  }

  // ── other admins ───────────────────────────────────────────────────────────

  async function removeUser(login: string): Promise<void> {
    if (busy) return;
    busy = true;
    draw();
    try {
      users = await clearUser(context, login);
      say(`Cleared the saved tokens of ${login}.`);
    } catch (error) {
      usersError = describeError(error);
    } finally {
      busy = false;
    }
    draw();
  }

  function othersBlock(): HTMLElement {
    const list = users?.users ?? [];
    const accounts = list.reduce((sum, user) => sum + user.accounts, 0);
    const summary = users
      ? list.length
        ? `Other users: ${list.length === 1 ? "1 has" : `${list.length} have`} ${plural(accounts, "personal account")} connected.`
        : "Other users: nobody else has a personal account connected."
      : loading || !usersError
        ? "Other users: reading..."
        : "Other users: not read.";
    return el(
      "section",
      { class: "ae-git-block", tabindex: "-1", "data-part": "others" },
      el("p", { class: "ae-git-line" }, summary),
      el("p", { class: "ae-card-field-status" }, "You see counts only, never another admin's repos, accounts or tokens. Clearing is for when someone leaves."),
      list.length
        ? el(
            "ul",
            { class: "ae-git-list" },
            ...list.map((user) => {
              const clear = button("Clear their tokens", `Delete every token ${user.login} saved here`, () =>
                confirmDialog(
                  clear,
                  `Clear the tokens of ${user.login}?`,
                  `Every GitHub token ${user.login} saved here, and their repo list, is deleted. They can connect again.`,
                  "Clear their tokens",
                  () => void removeUser(user.login),
                ),
                true,
                `Clear their tokens: ${user.login}`,
              );
              clear.disabled = busy || frozen;
              return el(
                "li",
                { class: "ae-git-item", tabindex: "-1", "data-user": user.login },
                accountLine(user.login, null, [clear], `${plural(user.accounts, "account")}, ${plural(user.repos, "repo")}.`),
              );
            }),
          )
        : null,
      usersError ? el("p", { class: "ae-card-error", role: "alert" }, usersError) : null,
    );
  }

  // ── my accounts ────────────────────────────────────────────────────────────

  async function removeMine(account: string): Promise<void> {
    if (busy) return;
    busy = true;
    mineError = null;
    draw();
    try {
      mine = await clearMine(context, account);
      say(`Removed ${account}.`);
    } catch (error) {
      mineError = describeError(error);
    } finally {
      busy = false;
    }
    draw();
  }

  async function runCheck(): Promise<void> {
    const token = connectInput.value;
    if (!token.trim() || busy) return;
    busy = true;
    connect.problem = null;
    draw();
    try {
      const found = await checkToken(context, token);
      pending = token;
      connect.checked = found;
      // Repos already on the list start ticked; a new account starts with none.
      connect.picks = new Set(found.already ?? []);
    } catch (error) {
      connect.problem = describeError(error);
    } finally {
      busy = false;
    }
    draw();
  }

  async function runSave(): Promise<void> {
    const token = pending;
    if (!token || busy || !connect.checked || !mine) return;
    busy = true;
    connect.problem = null;
    draw();
    let problem: string | null = null;
    try {
      const answer = await saveMine(context, {
        token,
        repos: [...connect.picks],
        revision: mine.revision,
      });
      mine = answer;
      say(`Saved ${connect.checked.github_login}.`);
    } catch (error) {
      const current = mineConflict(error);
      if (current) {
        mine = current;
        problem = "Your list changed elsewhere. It is up to date now; paste the token again to save.";
      } else {
        problem = describeError(error);
      }
    } finally {
      // The save answered: the token is gone from the input and from memory.
      wipeConnect();
      busy = false;
    }
    mineError = problem;
    draw();
  }

  function accountRow(account: MineAccount): HTMLElement {
    const whose = account.github_login || account.account;
    const replace = button("Replace", `Paste a new token for ${account.account}`, () => {
      wipeConnect();
      connect.open = true;
      connect.account = whose;
      draw();
      connectInput.focus();
    }, true, `Replace the token for ${whose}`);
    replace.disabled = busy || !keyOk();
    const remove = button("Remove", `Delete the saved token for ${account.account} and its repos`, () =>
      confirmDialog(
        remove,
        `Remove ${account.account}?`,
        `Your saved token for ${account.account} and its ${plural(account.repos, "repo")} are deleted from your list.`,
        "Remove",
        () => void removeMine(account.account),
      ),
      true,
      `Remove ${whose}`,
    );
    remove.disabled = busy;
    const day = dayOf(account.saved_at);
    return el(
      "li",
      { class: "ae-git-item", tabindex: "-1", "data-account": account.account },
      accountLine(
        whose,
        null,
        [replace, remove],
        account.unreadable
          ? "The server cannot read this token with its current key. Replace it. "
          : `${day ? `Saved ${day}` : "Saved"}, `,
        account.unreadable ? null : (expiryNode(account.expires_at) ?? "no expiry known"),
        account.unreadable ? null : ". ",
        `${plural(account.repos, "repo")}.`,
      ),
    );
  }

  function pickList(checked: CheckAnswer): HTMLElement {
    const picks = connect.picks;
    const saveWords = () => `Save ${plural(picks.size, "repo")}`;
    const save = button(saveWords(), "Save this token and these repos to your own list", () => void runSave(), false, `${saveWords()} for ${checked.github_login}`);
    save.disabled = busy || !keyOk();
    const cancel = button("Cancel", "Throw the token away and change nothing", () => {
      wipeConnect();
      draw();
    }, true, `Cancel the token for ${checked.github_login}`);
    cancel.disabled = busy;
    return el(
      "div",
      { class: "ae-git-picks" },
      el(
        "p",
        { class: "ae-git-line", role: "status" },
        `Signed in as ${checked.github_login}. ${plural(checked.repos.length, "repo")} visible.`,
        " ",
        expiryNode(checked.expires_at),
      ),
      el(
        "ul",
        { class: "ae-git-pick-list" },
        ...checked.repos.map((repo) => {
          const box = el("input", { type: "checkbox", class: "ae-card-check ae-git-pick", "data-repo": repo.repo });
          box.checked = picks.has(repo.repo);
          box.disabled = busy;
          box.addEventListener("change", () => {
            if (box.checked) picks.add(repo.repo);
            else picks.delete(repo.repo);
            save.textContent = saveWords();
            save.setAttribute("aria-label", `${saveWords()} for ${checked.github_login}`);
          });
          return el("li", {}, el("label", { class: "ae-git-pick-label" }, box, el("span", {}, repo.repo, repo.private ? " (private)" : "")));
        }),
      ),
      el("div", { class: "ae-card-save-row" }, save, cancel),
    );
  }

  function connectBlock(): HTMLElement {
    if (!keyKnown()) return el("p", { class: "ae-card-field-status" }, loading || !mineError ? "Reading..." : "Not read. Refresh the page to try again.");
    if (!keyOk()) return el("p", { class: "ae-card-field-status ae-git-nokey", role: "status" }, NO_KEY_TEXT);
    if (!connect.open) {
      return button("Connect another account", "Paste a GitHub token to read your own repos", () => {
        connect.open = true;
        draw();
        connectInput.focus();
      });
    }
    const whose = connect.account ?? "a new account";
    if (connect.checked) {
      // The token stays in the input, read only, until the save or the cancel answers.
      connectInput.disabled = true;
      return el("div", { class: "ae-git-form" }, tokenLabel(connectInput, connect.checked.github_login), connectInput, pickList(connect.checked), connect.problem ? el("p", { class: "ae-card-error", role: "alert" }, connect.problem) : null);
    }
    connectInput.disabled = busy || frozen;
    const check = button("Check", "Ask GitHub who this token belongs to and which repos it can read", () => void runCheck(), false, `Check the token for ${whose}`);
    check.disabled = busy || frozen;
    const cancel = button("Cancel", "Close this without saving", () => {
      wipeConnect();
      draw();
    }, true, `Cancel the token for ${whose}`);
    cancel.disabled = busy;
    connectInput.onkeydown = (event) => {
      if (event.key === "Enter") {
        event.preventDefault();
        void runCheck();
      }
    };
    return el(
      "div",
      { class: "ae-git-form" },
      tokenLabel(connectInput, whose),
      connectInput,
      el("div", { class: "ae-card-save-row" }, check, cancel),
      hintLine(context),
      connect.problem ? el("p", { class: "ae-card-error", role: "alert" }, connect.problem) : null,
    );
  }

  function mineBlock(): HTMLElement {
    const accounts = mine?.accounts ?? [];
    return el(
      "section",
      { class: "ae-git-block", tabindex: "-1", "data-part": "mine" },
      el("h5", {}, "My GitHub accounts"),
      el("p", { class: "ae-card-field-status" }, MINE_RULE),
      accounts.length ? el("ul", { class: "ae-git-list" }, ...accounts.map(accountRow)) : null,
      mineError ? el("p", { class: "ae-card-error", role: "alert" }, mineError) : null,
      connectBlock(),
    );
  }

  /**
   * Where the focus was when a draw took its control away (a save disables every button until it answers): the
   * account or part it was in (*home*), and the button's own words. *stand* holds the focus until the button is back.
   */
  let owed: { home: string; part: string; label: string | null; stand: HTMLElement | null } | null = null;

  const wordsOf = (item: HTMLElement): string => item.getAttribute("aria-label") ?? item.textContent ?? "";
  /** The repo or account an element belongs to, else its part of the page, as a selector. */
  function homeOf(from: HTMLElement): string {
    for (const name of ["repo", "owner", "account", "user", "part"]) {
      const value = from.closest<HTMLElement>(`[data-${name}]`)?.dataset[name];
      if (value) return `[data-${name}="${CSS.escape(value)}"]`;
    }
    return "";
  }

  function draw(): void {
    if (disposed) return;
    const active = document.activeElement;
    if (active instanceof HTMLElement && node.contains(active)) {
      if (active !== owed?.stand)
        owed = {
          home: homeOf(active),
          part: active.closest<HTMLElement>("[data-part]")?.dataset.part ?? "",
          label: active instanceof HTMLInputElement ? null : wordsOf(active),
          stand: null,
        };
    } else if (active !== document.body) owed = null;
    // Keep the token inputs alive across a redraw: detach, rebuild around them, reattach.
    node.replaceChildren(companyBlock(), othersBlock(), mineBlock());
    if (!owed) return;
    const free = (item: HTMLElement) => !(item as HTMLButtonElement).disabled && homeOf(item) === owed!.home;
    // The same input, else the button with the same words for the same account. Its words alone would find
    // another account's Replace or Clear (2026-12-23).
    const same =
      active instanceof HTMLInputElement && node.contains(active) && !active.disabled
        ? active
        : owed.label
          ? [...node.querySelectorAll<HTMLElement>("button, a")].find((item) => wordsOf(item) === owed!.label && free(item))
          : undefined;
    // A form that closed in a part with no account hands over to that part's own next control.
    const next = same ?? (!busy && owed.home.startsWith("[data-part=") ? [...node.querySelectorAll<HTMLElement>(":is(button, input)")].find(free) : undefined);
    const stand = next ?? (owed.home ? node.querySelector<HTMLElement>(owed.home) : null) ?? node.querySelector<HTMLElement>(`[data-part="${owed.part}"]`);
    stand?.focus({ preventScroll: true });
    // While a change runs the button can come back; after that the row itself is the place.
    owed = next || !busy ? null : { ...owed, stand };
  }

  draw();

  return {
    node,
    update(next, isFrozen) {
      // The day too: "expires" and its colour move with it while the answer stays the same.
      const sig = JSON.stringify([next, isFrozen, new Date().toDateString()]);
      if (sig === drawnFrom) return;
      drawnFrom = sig;
      row = next;
      frozen = isFrozen;
      draw();
    },
    load() {
      if (!loaded && !loading) void loadAll();
    },
    dispose() {
      disposed = true;
      wipeConnect();
      wipeCompany();
      wipeApp();
    },
  };
}
